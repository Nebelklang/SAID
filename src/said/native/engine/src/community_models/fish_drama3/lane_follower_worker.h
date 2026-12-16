#pragma once

#include <condition_variable>
#include <future>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <utility>

namespace said_placement {

class LaneFollowerWorker {
public:
    using Task = std::packaged_task<void()>;

    LaneFollowerWorker() : thread_([this] { run(); }) {}

    ~LaneFollowerWorker() {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            stopping_ = true;
        }
        ready_.notify_one();
        thread_.join();
    }

    std::future<void> submit(Task task) {
        auto done = task.get_future();
        {
            std::lock_guard<std::mutex> lock(mutex_);
            if (pending_.valid() || stopping_) {
                throw std::logic_error("Drama 3 follower is already queued or shutting down");
            }
            pending_ = std::move(task);
        }
        ready_.notify_one();
        return done;
    }

private:
    void run() {
        for (;;) {
            Task task;
            {
                std::unique_lock<std::mutex> lock(mutex_);
                ready_.wait(lock, [this] { return stopping_ || pending_.valid(); });
                if (!pending_.valid()) return;
                task = std::move(pending_);
            }
            task();
        }
    }

    std::mutex mutex_;
    std::condition_variable ready_;
    Task pending_;
    bool stopping_ = false;
    std::thread thread_;
};

// Run a single independent branch beside the caller. Both callbacks may
// borrow the caller's buffers. Always drain the worker before unwinding.
template<class Local,class Remote>
void run_pair(LaneFollowerWorker & worker,Local && local,Remote && remote) {
    auto done=worker.submit(LaneFollowerWorker::Task(std::forward<Remote>(remote)));
    try {
        local();
    } catch (...) {
        // Preserve the host exception if both branches failed.
        done.wait();
        throw;
    }
    done.get();
}

} // namespace said_placement
