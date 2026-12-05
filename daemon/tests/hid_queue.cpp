// Regression for a blocked writer: the last full state must survive saturation.
#include "hid_queue.h"
#include <cassert>
#include <future>

int main() {
    std::promise<void> entered, resume;
    auto gate = resume.get_future();
    std::vector<unsigned> written;
    HidQueue queue(2, [&](const HidReport8& report) {
        if (written.empty()) {
            entered.set_value();
            gate.wait();
        }
        written.push_back(report.bytes[2]);
        return report.bytes[2] != 6;  // Exercise failure accounting too.
    });
    auto put = [&](unsigned key) {
        HidReport8 r{};
        r.bytes[2] = key;
        assert(queue.submit(r));
    };
    put(4);
    entered.get_future().wait();
    put(6);
    put(7);
    put(8);
    put(0);
    resume.set_value();
    queue.finish();
    assert((written == std::vector<unsigned>{4, 6, 0}));
    assert(queue.replaced() == 2);
    assert(queue.failures() == 1);
}
