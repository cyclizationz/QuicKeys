#pragma once

#include <cstdint>
#include <fstream>
#include <string>
#include <stdexcept>
#include <time.h>
#include <vector>

// Optional instrumentation for the UDP worker. Each timed row is retained in
// preallocated storage and serialized only after the receive loop terminates.
struct EdgeSample {
    uint64_t send_ns{}, recv_ns{}, parsed_ns{}, state_ready_ns{}, write_start_ns{}, done_ns{};
    uint64_t lock_wait_ns{}, lock_hold_ns{}, prewrite_cpu_ns{}, total_cpu_ns{};
    bool handoff_ok{};
};

inline uint64_t thread_cpu_ns() {
    timespec ts{};
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts) != 0)
        throw std::runtime_error("reading thread CPU clock failed");
    return uint64_t(ts.tv_sec) * 1000000000ULL + ts.tv_nsec;
}

class EdgeTrace {
public:
    explicit EdgeTrace(const std::string& path) {
        if (path.empty()) return;
        output_.exceptions(std::ios::failbit | std::ios::badbit);
        output_.open(path);
        samples_.resize(65536);
    }
    bool enabled() const { return output_.is_open(); }
    void append(const EdgeSample& s) {
        if (count_ < samples_.size()) samples_[count_] = s;
        ++count_;
    }
    bool finish() {
        if (!enabled()) return true;
        output_ << "send_ns,recv_ns,parsed_ns,state_ready_ns,write_start_ns,done_ns,"
                   "lock_wait_ns,lock_hold_ns,prewrite_cpu_ns,total_cpu_ns,handoff_ok\n";
        for (size_t i = 0; i < count_ && i < samples_.size(); ++i) {
            const auto& s = samples_[i];
            output_ << s.send_ns << ',' << s.recv_ns << ',' << s.parsed_ns << ','
                    << s.state_ready_ns << ',' << s.write_start_ns << ',' << s.done_ns << ','
                    << s.lock_wait_ns << ',' << s.lock_hold_ns << ',' << s.prewrite_cpu_ns
                    << ',' << s.total_cpu_ns << ',' << s.handoff_ok << '\n';
        }
        output_.close();
        return count_ <= samples_.size();
    }
private:
    std::ofstream output_;
    std::vector<EdgeSample> samples_;
    size_t count_{};
};
