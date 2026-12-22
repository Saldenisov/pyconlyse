// Windows x64, MSVC /MD. Link to the public LImA Hamamatsu 1.11 import
// library. These public methods are missing from the SIP Python interface.
// The borrowed Camera* is owned by SIP throughout each synchronous call.
#include <cmath>
#include <string>

namespace lima::Hamamatsu {
class Camera {
public:
    __declspec(dllimport) std::string getParameter(std::string name);
    __declspec(dllimport) void setParameter(std::string name, double value);
};
}

extern "C" __declspec(dllexport) int vd2_property(
        lima::Hamamatsu::Camera* camera, const char* name, int write, double* value) noexcept {
    if (!camera || !name || !value) return -1;
    try {
        const std::string key(name);
        const bool writable = key == "TRIGGER POLARITY" || key == "TRIGGER TIMES"
            || key == "TRIGGER DELAY" || key == "READOUT SPEED"
            || key == "TRIGGER GLOBAL EXPOSURE" || key == "TRIGGER ACTIVE";
        if (!writable && (write || (key != "TRIGGER SOURCE" && key != "TRIGGER MODE")))
            return -2;
        if (write) {
            if (!std::isfinite(*value)) return -3;
            camera->setParameter(key, *value);
        }
        std::size_t end = 0;
        const auto text = camera->getParameter(key);
        *value = std::stod(text, &end);
        if (!std::isfinite(*value) || text.find_first_not_of(" \r\n\t", end) != std::string::npos)
            return -4;
        return 0;
    } catch (...) {
        return -5;  // Never allow an SDK exception to cross the C boundary.
    }
}
