#pragma once

// Index arithmetic only. Kept shared between the host contract test and CUDA.
#if defined(__CUDACC__)
#define SAID_INDEX_FN __host__ __device__ __forceinline__
#else
#define SAID_INDEX_FN inline
#endif

namespace said_expert_index {
inline constexpr char compact_name[] = "fish_drama3:q4k_compact";
struct Address {
    int route, feature, input;
};

template<bool compact>
SAID_INDEX_FN Address address(int index, int width, int input_slots, int active_slots) {
    const int route = index / width;
    const int slots = compact ? active_slots : 8;
    return {route, index % width, input_slots == 1 ? route / slots : route};
}

SAID_INDEX_FN bool valid(int id, int count) {
    return static_cast<unsigned>(id) < static_cast<unsigned>(count);
}

inline bool layout(bool compact, long long experts, long long slots) {
    return compact ? experts >= 1 && experts <= 256 && slots >= 1 && slots <= 8
                   : experts == 256 && slots == 8;
}
} // namespace said_expert_index
#undef SAID_INDEX_FN
