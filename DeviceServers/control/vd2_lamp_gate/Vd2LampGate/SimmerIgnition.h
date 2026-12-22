#pragma once

#include <stdint.h>

class SimmerIgnition {
 public:
  bool idle() const { return phase_ == Phase::Idle; }
  bool pulsing() const { return phase_ == Phase::Pulse; }
  bool ready() const { return phase_ == Phase::Ready; }
  bool can_arm() const { return idle() || ready(); }

  void start(unsigned long now, bool glow) {
    attempts_ = glow ? 0 : 1;
    seen_glow_ = glow;
    polled_ = false;
    phase_ = glow ? Phase::Confirm : Phase::Pulse;
    started_ = now;
    stable_ = false;
  }

  void cancel() { phase_ = Phase::Idle; }

  void polled(unsigned long now) {
    polled_ = true;
    last_poll_ = now;
  }

  // Called only after servicing the authenticated control socket, never by
  // the status monitor. A transient arc also permanently ends this pulse train.
  bool retry(unsigned long now) {
    if (phase_ != Phase::Confirm || seen_glow_ || attempts_ >= 3) return false;
    const unsigned long gap = now - started_;
    if (gap < 200) return false;
    if (gap >= 400 || !polled_ || now - last_poll_ >= 200) {
      phase_ = Phase::Failed;
      return false;
    }
    ++attempts_;
    polled_ = false;
    phase_ = Phase::Pulse;
    return true;
  }

  void update(unsigned long now, bool glow, bool pulse_active, bool valid = true) {
    if (idle()) return;
    if (!valid) {
      phase_ = Phase::Failed;
      return;
    }
    seen_glow_ = seen_glow_ || glow;
    if (pulsing()) {
      if (pulse_active) return;
      phase_ = Phase::Confirm;
      started_ = now;
    }
    if (ready() && !glow) phase_ = Phase::Failed;
    if (phase_ != Phase::Confirm) return;
    if (now - started_ >= confirmation_timeout_ms) {
      phase_ = Phase::Failed;
    } else if (!glow) {
      stable_ = false;
    } else if (!stable_) {
      stable_ = true;
      stable_since_ = now;
    } else if (now - stable_since_ >= stable_glow_ms) {
      phase_ = Phase::Ready;
    }
  }

 private:
  enum class Phase : uint8_t { Idle, Pulse, Confirm, Ready, Failed };
  static constexpr unsigned long stable_glow_ms = 1000;
  static constexpr unsigned long confirmation_timeout_ms = 4000;
  Phase phase_ = Phase::Idle;
  bool stable_ = false;
  uint8_t attempts_ = 0;
  bool seen_glow_ = false;
  bool polled_ = false;
  unsigned long last_poll_ = 0;
  unsigned long started_ = 0;
  unsigned long stable_since_ = 0;
};
