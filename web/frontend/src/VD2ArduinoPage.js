import VD2ArduinoStatus from './components/VD2ArduinoStatus';
import VD2FlashLamp from './components/VD2FlashLamp';
import './css/PumpProbeVD2.css';

export default function VD2ArduinoPage() {
  return (
    <main className="vd2-page">
      <div className="vd2-arduino-page">
        <header className="vd2-header">
          <h1>VD2 Arduino</h1>
          <a data-help="Return to VD2 Hardware setup." className="vd2-header-link" href="/pump-probe-vd2?tab=hardware">Back to Hardware setup</a>
        </header>
        <VD2ArduinoStatus checkOnOpen heading="Status" />
        <section className="vd2-card" aria-labelledby="vd2-flash-permit">
          <header><h2 id="vd2-flash-permit">Flash permit</h2></header>
          <VD2FlashLamp />
        </section>
      </div>
    </main>
  );
}
