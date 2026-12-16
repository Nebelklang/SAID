#pragma once

#include <ggml-cpu.h>
#include <stdexcept>

namespace said_balance {

inline bool eligible(const ggml_tensor & projection) {
    return projection.type == GGML_TYPE_Q4_K && projection.ne[0] == 2048 && projection.ne[1] == 512;
}

// One caller owns its total. The leader reads the follower's total only after joining.
template <class Compute>
ggml_status checked_compute(uint64_t expected, uint64_t & total, Compute compute,
                            uint64_t (*counter)() = ggml_cpu_balanced_q4_count) {
    const uint64_t before = counter();
    const auto status = compute();
    if (status != GGML_STATUS_SUCCESS) return status;
    const uint64_t observed = counter() - before;
    if (expected == 0 || observed != expected) {
        throw std::runtime_error("Q4 expert projection count differs from the lane plan");
    }
    total += observed;
    return status;
}

} // namespace said_balance
