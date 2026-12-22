#include <Arduino.h>
#include <avr/wdt.h>
#include <string.h>

#if defined(VD2_SIMMER_IGNITION_PULSE_MS)
#if !defined(VD2_ENABLE_ETHERNET) || !defined(VD2_SIMMER_A0) || !defined(VD2_A0_THRESHOLD_ADC)
#error "Simmer ignition needs the authenticated Ethernet profile and qualified A0 feedback"
#endif
#if !defined(__AVR_ATmega328P__) || F_CPU != 16000000UL
#error "Simmer ignition uses Timer1 and D8/PB0 on the 16 MHz Uno"
#endif
#include <util/atomic.h>
#include "SimmerIgnition.h"
#if defined(VD2_SIMMER_THREE_ATTEMPTS)
static_assert(VD2_SIMMER_IGNITION_PULSE_MS == 50, "Retry profile requires the 50 ms driver pulse");
#endif
static_assert(VD2_SIMMER_IGNITION_PULSE_MS > 0 && VD2_SIMMER_IGNITION_PULSE_MS <= 2000,
              "Specify a qualified momentary pulse, at most 2000 ms");
#endif

#if defined(VD2_ENABLE_ETHERNET)
#include <Ethernet.h>
#include <utility/w5100.h>
#include <vd2_lamp_key.h>
#endif

// Confirm the relay activation level and the relay state during Uno reset.
#if !defined(VD2_RELAY_ACTIVE)
#error "Specify the verified VD2_RELAY_ACTIVE level (HIGH or LOW)"
#endif

static_assert(VD2_RELAY_ACTIVE == HIGH || VD2_RELAY_ACTIVE == LOW, "Invalid relay polarity");

namespace {
#if defined(VD2_SIMMER_IGNITION_PULSE_MS)
// D8 is a logic signal for the external ignition driver with a reset-safe LOW default.
constexpr uint8_t ignition_pin = 8;
constexpr uint16_t ignition_timer_ticks = (F_CPU / 1000UL * VD2_SIMMER_IGNITION_PULSE_MS + 1023) / 1024;
SimmerIgnition ignition;
bool ignition_block_verified = false;

void stop_ignition_output() {
  PORTB &= ~_BV(PB0);
  TCCR1B = 0;
  TIMSK1 &= ~_BV(OCIE1A);
}

void start_ignition_output() {
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    TCCR1A = 0;
    TCCR1B = 0;
    TCNT1 = 0;
    OCR1A = ignition_timer_ticks - 1;
    TIFR1 = _BV(OCF1A);
    TIMSK1 |= _BV(OCIE1A);
    PORTB |= _BV(PB0);
    // End the pulse even if an Ethernet operation delays loop().
    TCCR1B = _BV(WGM12) | _BV(CS12) | _BV(CS10);
  }
}
#endif
#if defined(VD2_SIMMER_A0)
constexpr uint8_t glow_pin = A0;
#if defined(VD2_A0_MIN_ADC) || defined(VD2_A0_MAX_ADC)
#error "Use the qualified single VD2_A0_THRESHOLD_ADC or omit it for monitoring only"
#endif
#if defined(VD2_A0_THRESHOLD_ADC)
static_assert(VD2_A0_THRESHOLD_ADC > 0 && VD2_A0_THRESHOLD_ADC < 1023,
              "Invalid simmer ADC threshold");
constexpr bool threshold_configured = true;
#else
constexpr bool threshold_configured = false;
#endif
unsigned int adc_now = 0;
unsigned int adc_min = 1023;
unsigned int adc_max = 0;
bool glow_ok = false;
#else
constexpr uint8_t glow_pin = 2;
#endif
#if defined(VD2_ENABLE_ETHERNET)
// Ethernet Shield 2 uses D4 for SD chip select and D10 for W5500.
constexpr uint8_t relay_pins[] = {3, 7, 5, 6};
constexpr uint8_t sd_select_pin = 4;
constexpr uint8_t ethernet_select_pin = 10;
uint8_t ethernet_mac[] = {0x02, 0x56, 0x44, 0x32, 0x00, 0x30};
const IPAddress ethernet_ip(10, 20, 30, 48);
const IPAddress ethernet_subnet(255, 255, 255, 0);
const IPAddress controller_ip(10, 20, 30, 202);
constexpr char ethernet_key[] = VD2_ETHERNET_KEY;
static_assert(sizeof(ethernet_key) == 33, "Ethernet key must have 32 hex digits");
EthernetServer server(8648);
EthernetClient client;
bool authenticated = false;
unsigned long connected_at = 0;
EthernetServer monitor_server(8649);
EthernetClient monitor_client;
bool monitor_authenticated = false;
bool monitor_sent_initial = false;
bool monitor_last_glow = false;
bool monitor_last_permit = false;
unsigned long monitor_connected_at = 0;
unsigned long monitor_last_sent = 0;
constexpr unsigned long monitor_heartbeat_ms = 10000;
constexpr uint16_t w5500_socket_base = 0x1000;  // Arduino Ethernet's socket address space
constexpr uint16_t w5500_socket_stride = 0x100;
constexpr uint16_t tcp_keepalive_register = 0x002f;  // W5500 Sn_KPALVTR
#else
constexpr uint8_t relay_pins[] = {3, 4, 5, 6};
constexpr unsigned long lease_ms = 1200;
unsigned long renewed_at = 0;
#endif
constexpr char prefix[] = "VD2-LAMP/1 ";
constexpr uint8_t relay_off = VD2_RELAY_ACTIVE == HIGH ? LOW : HIGH;
enum class DropCause : uint8_t { Boot, Block, GlowLow, LeaseExpired, Disconnect, InvalidCommand };
DropCause last_drop = DropCause::Boot;
bool permitted = false;
char line[sizeof(prefix) + 5 + 32];
size_t used = 0;
bool discard = false;
#if defined(VD2_ENABLE_ETHERNET)
char monitor_line[sizeof(line)];
uint8_t monitor_used = 0;

bool valid_authentication(const char *command) {
  if (strncmp(command, "AUTH ", 5) != 0 || strlen(command + 5) != sizeof(ethernet_key) - 1) return false;
  uint8_t difference = 0;
  for (size_t i = 0; i < sizeof(ethernet_key) - 1; ++i) difference |= command[i + 5] ^ ethernet_key[i];
  return difference == 0;
}
#endif

#if defined(VD2_SIMMER_A0)
void sample_simmer() {
  adc_now = analogRead(glow_pin);
  if (adc_now < adc_min) adc_min = adc_now;
  if (adc_now > adc_max) adc_max = adc_now;
#if defined(VD2_A0_THRESHOLD_ADC)
  // Min/max are telemetry only. A clipped ADC value cannot verify the input.
  // Removing the signal revokes permission. Recovery still requires a new ARM.
  glow_ok = adc_now >= VD2_A0_THRESHOLD_ADC && adc_now != 1023;
#else
  glow_ok = false;
#endif
}
#endif

bool glow_present() {
#if defined(VD2_SIMMER_A0)
  return glow_ok;
#else
  return digitalRead(glow_pin) == HIGH;
#endif
}

void revoke(DropCause cause) {
  if (permitted) last_drop = cause;
  permitted = false;
#if defined(VD2_SIMMER_IGNITION_PULSE_MS)
  ignition_block_verified = false;
  ignition.cancel();
  ATOMIC_BLOCK(ATOMIC_RESTORESTATE) {
    stop_ignition_output();
  }
#endif
}

const char *drop_cause_name() {
  switch (last_drop) {
    case DropCause::Block: return "BLOCK";
#if defined(VD2_SIMMER_A0)
    case DropCause::GlowLow: return threshold_configured ? "A0_LOW" : "A0_UNSET";
#else
    case DropCause::GlowLow: return "D2_LOW";
#endif
    case DropCause::LeaseExpired: return "LEASE_EXPIRED";
    case DropCause::Disconnect: return "DISCONNECT";
    case DropCause::InvalidCommand: return "INVALID_COMMAND";
    default: return "BOOT";
  }
}

void drive_relays() {
#if defined(VD2_SIMMER_A0)
  sample_simmer();
#endif
  if (permitted) {
    if (!glow_present()) revoke(DropCause::GlowLow);
#if !defined(VD2_ENABLE_ETHERNET)
    else if (millis() - renewed_at >= lease_ms) revoke(DropCause::LeaseExpired);
#endif
  }
#if defined(VD2_SIMMER_IGNITION_PULSE_MS)
  ignition.update(millis(), glow_present(), PORTB & _BV(PB0), adc_now != 1023);
#endif
  const uint8_t level = permitted ? VD2_RELAY_ACTIVE : relay_off;
  for (const uint8_t pin : relay_pins) digitalWrite(pin, level);
}

bool send_response(Stream &transport, const char *response) {
  const size_t length = strlen(response);
  return transport.availableForWrite() >= static_cast<int>(length)
      && transport.write(response, length) == length;
}

bool send_state(Stream &transport, const char *command, bool glow) {
  char response[32];
  snprintf(response, sizeof(response), "%s%s %d %d\r\n", prefix, command, glow, permitted);
  return send_response(transport, response);
}

bool handle_line(Stream &transport) {
  const char *command = line + sizeof(prefix) - 1;
  if (strncmp(line, prefix, sizeof(prefix) - 1) != 0) {
    revoke(DropCause::InvalidCommand);
    return false;
  }
#if defined(VD2_ENABLE_ETHERNET)
  if (!authenticated) {
    if (!valid_authentication(command)) return false;
#if defined(VD2_SIMMER_IGNITION_PULSE_MS)
    authenticated = send_response(transport, "VD2-LAMP/1 AUTH OK IGNITION\r\n");
#else
    authenticated = send_response(transport, "VD2-LAMP/1 AUTH OK LATCHED\r\n");
#endif
    return authenticated;
  }
#endif
#if defined(VD2_SIMMER_IGNITION_PULSE_MS)
  if (strcmp(command, "IGNITE") == 0) {
    drive_relays();
    if (!ignition_block_verified || permitted || !ignition.idle() || adc_now == 1023) return false;
    ignition_block_verified = false;
    if (!send_state(transport, command, glow_present())) return false;
    sample_simmer();
    if (adc_now == 1023) return false;
    ignition.start(millis(), glow_present());
    if (ignition.pulsing()) start_ignition_output();
    return true;
  }
  if (strcmp(command, "IGNITION") == 0) {
    drive_relays();
    if (!send_state(transport, command, ignition.ready())) return false;
#if defined(VD2_SIMMER_THREE_ATTEMPTS)
    ignition.polled(millis());
#endif
    return true;
  }
#endif
  if (strcmp(command, "BLOCK") == 0) {
    revoke(DropCause::Block);
#if defined(VD2_SIMMER_IGNITION_PULSE_MS)
    drive_relays();
    ignition_block_verified = send_state(transport, command, glow_present());
    return ignition_block_verified;
#endif
  } else if (strcmp(command, "ARM") == 0) {
#if defined(VD2_SIMMER_A0)
    sample_simmer();
#endif
    permitted = glow_present();
#if defined(VD2_SIMMER_IGNITION_PULSE_MS)
    ignition_block_verified = false;
    permitted = permitted && ignition.can_arm();
#endif
    if (!permitted) last_drop = DropCause::GlowLow;
#if !defined(VD2_ENABLE_ETHERNET)
    renewed_at = millis();
  } else if (strcmp(command, "KEEP") == 0) {
    if (permitted) renewed_at = millis();
#endif
  } else if (strcmp(command, "DIAG") == 0) {
    drive_relays();
    char diagnostic[48];
    snprintf(diagnostic, sizeof(diagnostic), "%sDIAG %d %d %s\r\n",
             prefix, glow_present(), permitted, drop_cause_name());
    return send_response(transport, diagnostic);
  } else if (strcmp(command, "STATUS") != 0) {
    revoke(DropCause::InvalidCommand);
    return false;
  }
  drive_relays();
  return send_state(transport, command, glow_present());
}

void reset_line() {
  used = 0;
  discard = false;
}

bool poll_line(Stream &transport) {
  if (!transport.available()) return true;
  const int byte = transport.read();
  if (byte == '\n') {
    line[used] = '\0';
    const bool valid = !discard && handle_line(transport);
    reset_line();
    return valid;
  }
  if (byte < ' ' || byte > '~' || used == sizeof(line) - 1) {
    discard = true;
    revoke(DropCause::InvalidCommand);
  } else if (!discard) {
    line[used++] = static_cast<char>(byte);
  }
  return true;
}

#if defined(VD2_ENABLE_ETHERNET)
void disconnect_client() {
  revoke(DropCause::Disconnect);
  drive_relays();
  authenticated = false;
  reset_line();
  client.stop();
}

void poll_ethernet() {
  if (client && (Ethernet.linkStatus() == LinkOFF || client.status() != SnSR::ESTABLISHED
                 || (!authenticated && millis() - connected_at >= 2500))) {
    disconnect_client();
  }
  if (!client) {
    client = server.accept();
    if (!client) return;
    client.setConnectionTimeout(20);
    if (client.remoteIP() != controller_ip || Ethernet.hardwareStatus() != EthernetW5500) {
      disconnect_client();
      return;
    }
    // Let the Ethernet chip detect an idle peer loss without renewing the permit.
    const uint16_t address = w5500_socket_base + client.getSocketNumber() * w5500_socket_stride
                             + tcp_keepalive_register;
    SPI.beginTransaction(SPI_ETHERNET_SETTINGS);
    W5100.write(address, 1);
    const bool tcp_timeout_enabled = W5100.read(address) == 1;
    SPI.endTransaction();
    if (!tcp_timeout_enabled) {
      disconnect_client();
      return;
    }
    connected_at = millis();
  }
  if (!poll_line(client)) {
    disconnect_client();
    return;
  }
#if defined(VD2_SIMMER_IGNITION_PULSE_MS) && defined(VD2_SIMMER_THREE_ATTEMPTS)
  // Process BLOCK/disconnect first. Do not retry while a command is arriving.
  if (authenticated && !permitted && !ignition.idle() && !ignition.ready()
      && !ignition.pulsing() && !used && !discard && !client.available()) {
    sample_simmer();
    const unsigned long now = millis();
    ignition.update(now, glow_present(), PORTB & _BV(PB0), adc_now != 1023);
    if (!(PORTB & _BV(PB0)) && ignition.retry(now)) start_ignition_output();
  }
#endif
}

void disconnect_monitor() {
  monitor_authenticated = false;
  monitor_sent_initial = false;
  monitor_used = 0;
  monitor_client.stop();
}

bool send_monitor_state(const char *kind, bool glow, bool permit) {
#if defined(VD2_SIMMER_A0)
  char response[48];
  snprintf(response, sizeof(response), "%s%s %d %d A0 %u %u %u %d\r\n",
           prefix, kind, glow, permit, adc_now, adc_min, adc_max, threshold_configured);
#else
  char response[32];
  snprintf(response, sizeof(response), "%s%s %d %d\r\n", prefix, kind, glow, permit);
#endif
  if (!send_response(monitor_client, response)) return false;
#if defined(VD2_SIMMER_A0)
  adc_min = 1023;
  adc_max = 0;
#endif
  monitor_last_glow = glow;
  monitor_last_permit = permit;
  monitor_last_sent = millis();
  monitor_sent_initial = true;
  return true;
}

bool read_monitor_command() {
  if (!monitor_client.available()) return true;
  const int byte = monitor_client.read();
  if (byte != '\n') {
    if (byte < ' ' || byte > '~' || monitor_used == sizeof(monitor_line) - 1) return false;
    monitor_line[monitor_used++] = static_cast<char>(byte);
    return true;
  }
  monitor_line[monitor_used] = '\0';
  monitor_used = 0;
  if (strncmp(monitor_line, prefix, sizeof(prefix) - 1) != 0) return false;
  const char *command = monitor_line + sizeof(prefix) - 1;
  if (!monitor_authenticated) {
    monitor_authenticated = valid_authentication(command)
        && send_response(monitor_client, "VD2-LAMP/1 AUTH OK MONITOR\r\n");
    return monitor_authenticated;
  }
  if (strcmp(command, "STATUS") != 0) return false;
  drive_relays();
  return send_monitor_state("STATUS", glow_present(), permitted);
}

void poll_monitor() {
  if (monitor_client && (monitor_client.status() != SnSR::ESTABLISHED
                         || (!monitor_authenticated && millis() - monitor_connected_at >= 2500))) {
    disconnect_monitor();
  }
  if (!monitor_client) {
    monitor_client = monitor_server.accept();
    if (!monitor_client) return;
    monitor_client.setConnectionTimeout(20);
    if (monitor_client.remoteIP() != controller_ip || Ethernet.hardwareStatus() != EthernetW5500) {
      disconnect_monitor();
      return;
    }
    monitor_connected_at = millis();
  }
  if (!read_monitor_command()) {
    disconnect_monitor();
    return;
  }
  if (!monitor_authenticated) return;
  const bool glow = glow_present();
  if ((!monitor_sent_initial || glow != monitor_last_glow || permitted != monitor_last_permit
       || millis() - monitor_last_sent >= monitor_heartbeat_ms)
      && !send_monitor_state("EVENT", glow, permitted)) {
    disconnect_monitor();
  }
}
#endif
}

#if defined(VD2_SIMMER_IGNITION_PULSE_MS)
ISR(TIMER1_COMPA_vect) {
  stop_ignition_output();
}
#endif

void setup() {
#if defined(VD2_SIMMER_IGNITION_PULSE_MS)
  digitalWrite(ignition_pin, LOW);
  pinMode(ignition_pin, OUTPUT);
#endif
  for (const uint8_t pin : relay_pins) {
    digitalWrite(pin, relay_off);
    pinMode(pin, OUTPUT);
  }
  // The signal interface must drive or pull the input LOW when disconnected.
  pinMode(glow_pin, INPUT);
#if defined(VD2_SIMMER_A0)
  analogReference(DEFAULT); // AVcc, nominally 5 V on the Uno
  analogRead(glow_pin);      // Discard the first conversion after reset.
  sample_simmer();
#endif
#if defined(VD2_ENABLE_ETHERNET)
  digitalWrite(sd_select_pin, HIGH);
  pinMode(sd_select_pin, OUTPUT);
  Ethernet.init(ethernet_select_pin);
  const IPAddress unset(0, 0, 0, 0);
  Ethernet.begin(ethernet_mac, ethernet_ip, unset, unset, ethernet_subnet);
  Ethernet.setRetransmissionTimeout(40);
  Ethernet.setRetransmissionCount(2);
  server.begin();
  monitor_server.begin();
#else
  Serial.begin(115200);
#endif
  wdt_enable(WDTO_500MS);
}

void loop() {
  drive_relays();
  wdt_reset();
#if defined(VD2_ENABLE_ETHERNET)
  poll_ethernet();
#else
  if (!poll_line(Serial)) revoke(DropCause::InvalidCommand);
#endif
  drive_relays();
#if defined(VD2_ENABLE_ETHERNET)
  poll_monitor();
#endif
}
