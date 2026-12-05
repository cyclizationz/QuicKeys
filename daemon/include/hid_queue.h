#pragma once
#include "hid_report.h"
#include <condition_variable>
#include <functional>
#include <mutex>
#include <pthread.h>
#include <thread>
#include <utility>
#include <vector>

// One consumer owns the device stream. Replace the newest waiting state
// only on saturation so a stationary final key-up is retained after drain.
class HidQueue {
public:
    using Writer = std::function<bool(const HidReport8&)>;
    HidQueue(size_t capacity, Writer write) : slots_(capacity), write_(std::move(write)) {
        if (capacity) worker_ = std::thread([this] { consume(); });
    }
    ~HidQueue() { finish(); }
    bool queued() const { return !slots_.empty(); }
    bool submit(const HidReport8& report) {
        if (!queued()) return write_(report);
        std::lock_guard<std::mutex> lock(mu_);
        if (closing_) return false;
        if (count_ == slots_.size()) {
            slots_[(head_ + count_ - 1) % slots_.size()] = report;
            ++replaced_;
        } else {
            slots_[(head_ + count_) % slots_.size()] = report;
            ++count_;
        }
        cv_.notify_one();
        return true;
    }
    void finish() {
        if (!worker_.joinable()) return;
        {
            std::lock_guard<std::mutex> lock(mu_);
            closing_ = true;
        }
        cv_.notify_one();
        worker_.join();
    }
    // Read after finish() and after all producers have stopped.
    size_t replaced() const { return replaced_; }
    size_t failures() const { return failures_; }
private:
    void consume() {
        pthread_setname_np(pthread_self(), "qk-hid-writer");
        for (;;) {
            HidReport8 next;
            {
                std::unique_lock<std::mutex> lock(mu_);
                cv_.wait(lock, [&]{ return closing_ || count_; });
                if (!count_) return;
                next = slots_[head_];
                head_ = (head_ + 1) % slots_.size();
                --count_;
            }
            if (!write_(next)) ++failures_;
        }
    }
    std::vector<HidReport8> slots_;
    Writer write_;
    std::mutex mu_;
    std::condition_variable cv_;
    size_t head_{}, count_{}, replaced_{}, failures_{};
    bool closing_{};
    std::thread worker_;
};
