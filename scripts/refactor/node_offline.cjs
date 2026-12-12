// Preload during the software-only frontend gate to block TCP, including
// the local application. Leave filesystem-based process IPC available.
const net = require('node:net');

const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {
  const options = Array.isArray(args[0]) ? args[0][0] : args[0];
  const isPipe = typeof options === 'string' ? Number.isNaN(Number(options))
    : typeof options?.path === 'string' && options.port == null;
  if (isPipe) return connect.apply(this, args);

  // Reject after HTTP clients can register their error handler and abort request.
  process.nextTick(() => this.destroy(Object.assign(
    new Error('TCP disabled for the software-only test lane'), { code: 'ENETUNREACH' },
  )));
  return this;
};
