import workspace from './elyseSupervisionWorkspace.json';
import {followElyseTarget, targetLimits, validateTarget} from './elyseAlignmentTarget';
import {readBankField} from './elyseLiveProjection';

const shared = workspace.lines.direct.rows.filter(row => row.index === 1 || row.index === 2)
  .map(row => ({...row, commandLine:'direct'}));
const changed = (a,b) => Math.abs(a-b) > 1e-6;

export function savedShared(snapshot) {
  if (snapshot.elyse_shared === undefined && snapshot.elyse_channels === undefined) return [];
  const focusOnly = snapshot.elyse_focale_only === true && snapshot.elyse_shared === false;
  if (snapshot.elyse_shared === false && !focusOnly) return [];
  if ((!focusOnly && snapshot.elyse_shared !== true) || !Array.isArray(snapshot.elyse_channels) || !snapshot.elyse) {
    throw new Error('Incomplete ELYSE snapshot. Check Focale and Phase HF / Laser.');
  }
  return shared.filter(row => !focusOnly || row.index === 1).map(row => {
    const matches = snapshot.elyse_channels.filter(item => item.line === row.commandLine && item.id === row.index);
    const point = matches[0];
    if (matches.length !== 1 || point.uid !== row.uid || point.name !== row.label || point.unit !== row.unit ||
        point.consigne?.quality !== 'FRESH' || !Number.isFinite(point.consigne.value)) {
      throw new Error(row.label + ' saved setpoint is missing, stale or invalid.');
    }
    validateTarget(row,point.consigne.value);
    return point.consigne.value;
  });
}

function readShared(payload,row) {
  const {bank,index}=row.consigne;
  const sample=readBankField(payload,bank,index,'number');
  if (payload.server_state !== 'ON' || sample.quality !== 'FRESH') throw new Error(row.label+' setpoint is unavailable or stale.');
  validateTarget(row,sample.value);
  return sample.value;
}

export async function planShared(snapshot,telemetry) {
  const targets=savedShared(snapshot);
  if (!targets.length) return [];
  const payload=await telemetry();
  return targets.map((target,index)=>{
    const row=shared[index],start=readShared(payload,row),{step,digits}=targetLimits(row);
    return {row,start,target,digits,needsRange:changed(start,target) && Math.abs(start-target)<step-1e-6};
  });
}

export const sharedChanged=plan=>plan?.some(({start,target})=>changed(start,target));
export const needsMode=plan=>plan?.some(item=>item.needsRange && ![1,10].includes(item.mode));
export function checkShared(plan,values) {
  if (values.length!==plan.length || plan.some(({start},index)=>changed(start,values[index]))) {
    throw new Error('Focale or Phase HF / Laser changed. Review the saved settings again.');
  }
}
export function sharedOperations(plan) {
  return plan.filter(({start,target})=>changed(start,target)).flatMap(({row})=>
    ['increase','decrease','increase_large','decrease_large','range'].map(action=>'magnets.direct.'+row.index+'.'+action));
}

// The phase sensor is HF1. Only a fresh Consigne confirms an HF/Laser command.
export async function restoreShared({plan,telemetry,sequence,session,checkpoint,report,now,sleep}) {
  if (!plan.length) return;
  if (needsMode(plan)) throw new Error('Confirm the X1/X10 range before restore.');
  const known=plan.map(item=>item.start);
  const read=async(active=-1)=>{
    checkpoint();
    const payload=await telemetry();
    checkpoint();
    plan.forEach(({row},i)=>{
      if(i!==active && changed(readShared(payload,row),known[i])) throw new Error(row.label+' changed outside restore.');
    });
    return payload;
  };
  for (const [index,{row,start,target,mode}] of plan.entries()) {
    if (!changed(start,target)) continue;
    await read();
    report('Restoring ELYSE · '+row.label);
    try {
      await followElyseTarget({row,start,target:()=>target,sequence,expectedSession:session,checkpoint,
        telemetry:()=>read(index),progress:value=>{known[index]=value;},now,sleep,
        range:mode ? {mode,session,at:start} : undefined});
    } catch (error) {
      error.message=row.label+' · '+error.message;
      throw error;
    }
  }
  await read();
}
