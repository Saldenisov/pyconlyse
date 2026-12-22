// Native state-machine test only. No Uno, network connection or driver needed.
#include <cassert>
#include <cstdio>
#include "../../DeviceServers/control/vd2_lamp_gate/Vd2LampGate/SimmerIgnition.h"

static void simulate(unsigned int success_at, unsigned long origin) {
    SimmerIgnition gate;
    gate.start(origin, success_at == 0);
    unsigned int pulses = gate.pulsing() ? 1 : 0;
    unsigned long until = pulses ? 50 : 0;
    for (unsigned long t = 0; t <= 7000; ++t) {
        bool arc = success_at == 0 || (pulses == success_at && t >= until + 50);
        gate.update(origin + t, arc, t < until);
        if (t % 100 == 0) gate.polled(origin + t);
        if (gate.retry(origin + t)) {
            assert(!arc && t == until + 200 && pulses < 3);
            ++pulses;
            until = t + 50;
        }
        if (gate.can_arm()) {
            assert(arc && gate.ready());
            assert(t >= (success_at == 0 ? 1000UL : until + 1050));
        }
    }
    assert(pulses == (success_at > 3 ? 3 : success_at));
    assert(gate.ready() == (success_at <= 3));
}

int main() {
    for (unsigned int attempt = 0; attempt <= 4; ++attempt) {
        simulate(attempt, 0);
        simulate(attempt, ~0UL - 150);
    }
    SimmerIgnition gate;
    gate.start(0, false);
    gate.update(25, true, true);
    gate.update(50, false, false);
    gate.polled(200);
    assert(!gate.retry(250) && !gate.can_arm());  // transient high
    gate.update(4050, false, false);
    assert(!gate.retry(4050) && !gate.can_arm());
    gate.cancel();
    gate.start(0, false);
    gate.update(50, false, false);
    gate.polled(200);
    gate.cancel();
    assert(!gate.retry(250) && gate.idle());  // BLOCK or disconnect
    gate.start(0, false);
    gate.update(50, false, false);
    assert(!gate.retry(250) && !gate.can_arm()); // no control polling
    gate.polled(300);
    assert(!gate.retry(300));
    gate.cancel();
    gate.start(0, false);
    gate.update(50, false, false);
    gate.polled(100);
    assert(!gate.retry(300)); // stale poll
    gate.cancel();
    gate.start(0, false);
    gate.update(50, false, false);
    gate.polled(430);
    assert(!gate.retry(450)); // delayed loop
    gate.cancel();
    gate.start(0, false);
    gate.update(50, false, false);
    gate.polled(200);
    gate.update(249, false, false, false);
    assert(!gate.retry(250) && !gate.can_arm()); // clipped ADC
    gate.cancel();
    gate.start(0, true);
    gate.update(0, true, false);
    gate.update(1000, true, false);
    assert(gate.ready());
    gate.update(1001, false, false);
    assert(!gate.retry(1050) && !gate.can_arm());
    std::puts("PASS: 0/1/2/3 pulses, failure, rollover, dropout, cancel, polling, saturation");
}
