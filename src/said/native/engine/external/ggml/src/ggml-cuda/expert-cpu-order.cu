// Q4_K expert projections and gated activation in x86 AVX2 CPU evaluation order.
#include "expert-cpu-order.cuh"
#include "ggml-cuda.h"
#include "ggml-impl.h"
#include "ggml-backend-impl.h"

#include <climits>
#include <type_traits>

#if !defined(GGML_USE_HIP) && !defined(GGML_USE_MUSA)

namespace {

// One lane of ggml-cpu/vec.h's AVX2 ggml_v_expf. Use unsigned wraparound
// for the exponent bits and preserve the original FMA and rounding boundaries.
__device__ __forceinline__ float avx2_exp_lane(float x) {
    const float r = 0x1.8p23f;
    const float z = __fmaf_rn(x, 0x1.715476p+0f, r);
    const float n = __fsub_rn(z, r);
    const float b = __fmaf_rn(-n, 0x1.7f7d1cp-20f, __fmaf_rn(-n, 0x1.62e4p-1f, x));
    const unsigned e = __float_as_uint(z) << 23;
    const float k = __uint_as_float(e + 0x3f800000u);
    const float u = __fmul_rn(b, b);
    const float high = __fmaf_rn(0x1.0e4020p-7f, b, 0x1.573e2ep-5f);
    const float low  = __fmaf_rn(0x1.555e66p-3f, b, 0x1.fffdb6p-2f);
    const float j = __fmaf_rn(__fmaf_rn(high, u, low), u, __fmul_rn(0x1.ffffecp-1f, b));
    if (fabsf(n) > 126.0f) {
        const unsigned g = n <= 0.0f ? 0x82000000u : 0u;
        const float s1 = __uint_as_float(g + 0x7f000000u);
        if (fabsf(n) > 192.0f) return __fmul_rn(s1, s1);
        const float s2 = __uint_as_float(e - g);
        return __fmul_rn(__fmaf_rn(s2, j, s2), s1);
    }
    return __fmaf_rn(j, k, k);
}

__global__ void swiglu_cpu_order(const float * gate, const float * up, float * result, int count) {
    const int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= count) return;
    const float x = gate[i];
    // AVX2 subtracts from +0 and rounds the division before multiplying by Up.
    const float exp_neg = avx2_exp_lane(__fsub_rn(0.0f, x));
    const float silu = __fdiv_rn(x, __fadd_rn(1.0f, exp_neg));
    result[i] = __fmul_rn(silu, up[i]);
}

__global__ void quantize_cpu_order(const float * hidden, block_q8_K * quantized) {
    auto & result = quantized[blockIdx.x];
    const unsigned i = threadIdx.x;
    __shared__ float block[QK_K];
    __shared__ float inverse_scale;
    __shared__ int8_t values[QK_K];
    block[i] = hidden[blockIdx.x * QK_K + i];
    __syncthreads();
    if (i == 0) {
        float maximum = 0.0f;
        float magnitude = 0.0f;
        for (int j = 0; j < QK_K; ++j) {
            const float absolute = fabsf(block[j]);
            if (absolute > magnitude) {
                magnitude = absolute;
                maximum = block[j];
            }
        }
        inverse_scale = magnitude == 0.0f ? 0.0f : __fdiv_rn(-127.0f, maximum);
        result.d = magnitude == 0.0f ? 0.0f : __fdiv_rn(1.0f, inverse_scale);
    }
    __syncthreads();
    const int value = __float2int_rn(__fmul_rn(inverse_scale, block[i]));
    values[i] = static_cast<int8_t>(min(127, value));
    result.qs[i] = values[i];
    __syncthreads();
    if (i < QK_K / 16) {
        int sum = 0;
        for (unsigned j = 0; j < 16; ++j) sum += values[i * 16 + j];
        result.bsums[i] = static_cast<int16_t>(sum);
    }
}

__device__ __forceinline__ void unpack_scale_and_min(int group, const uint8_t * packed, int & scale, int & minimum) {
    if (group < 4) {
        scale = packed[group] & 63;
        minimum = packed[group + 4] & 63;
    } else {
        scale = (packed[group + 4] & 15) | ((packed[group - 4] >> 6) << 4);
        minimum = (packed[group + 4] >> 4) | ((packed[group] >> 6) << 4);
    }
}

template<bool compact>
__global__ void projection_cpu_order(const block_q4_K * weights, const block_q8_K * hidden,
                                     const int32_t * routes, float * result, int output_width,
                                     int row_blocks, int input_slots, int output_count,
                                     int active_slots, int bank_size) {
    constexpr int lanes_per_value = 8;
    const int lane = threadIdx.x % lanes_per_value;
    const int idx = (blockIdx.x * blockDim.x + threadIdx.x) / lanes_per_value;
    if (idx >= output_count) return;

    const auto addr = said_expert_index::address<compact>(idx, output_width, input_slots, active_slots);
    const int expert = routes[addr.route];
    if (compact && !said_expert_index::valid(expert, bank_size)) {
        // Never index another expert on invalid input. The host rejects
        // nonfinite results before restoring the original slot order.
        if (lane == 0) result[idx] = __int_as_float(0x7fc00000);
        return;
    }
    const auto * matrix = weights + (expert * output_width + addr.feature) * row_blocks;
    const auto * activation = hidden + addr.input * row_blocks;

    float dot = 0.0f;
    float minimum_terms = 0.0f;
    for (int b = 0; b < row_blocks; ++b) {
        const auto & w = matrix[b];
        const auto & a = activation[b];
        int scaled_sum = 0;
        for (int group = 0; group < 8; ++group) {
            int scale, minimum;
            unpack_scale_and_min(group, w.scales, scale, minimum);
            const auto * q4_bytes = w.qs + (group / 2) * 32 + lane * 4;
            const auto * q8_bytes = a.qs + group * 32 + lane * 4;
            const auto q4_packed = *reinterpret_cast<const uint32_t *>(q4_bytes);
            const auto q8_packed = *reinterpret_cast<const int *>(q8_bytes);
            const int nibbles = (q4_packed >> ((group & 1) * 4)) & 0x0f0f0f0f;
            scaled_sum += scale * ggml_cuda_dp4a(nibbles, q8_packed, 0);
        }
        if (lane < 4) {
            const int group = lane * 2;
            int scale, first, second;
            unpack_scale_and_min(group, w.scales, scale, first);
            unpack_scale_and_min(group + 1, w.scales, scale, second);
            const int sum = (int(a.bsums[group * 2]) + a.bsums[group * 2 + 1]) * first +
                            (int(a.bsums[group * 2 + 2]) + a.bsums[group * 2 + 3]) * second;
            const float dmin = __fmul_rn(-a.d, __high2float(w.dm));
            minimum_terms = __fmaf_rn(dmin, __int2float_rn(sum), minimum_terms);
        }
        const float d = __fmul_rn(a.d, __low2float(w.dm));
        dot = __fmaf_rn(d, __int2float_rn(scaled_sum), dot);
    }
    // Fold AVX2 lanes 4-7 into lanes 0-3 before the two horizontal adds.
    const unsigned mask = __activemask();
    const float lower_plus_upper = __fadd_rn(dot, __shfl_xor_sync(mask, dot, 4, lanes_per_value));
    const float pair = __fadd_rn(lower_plus_upper, __shfl_xor_sync(mask, lower_plus_upper, 2, lanes_per_value));
    const float dot_total = __fadd_rn(pair, __shfl_xor_sync(mask, pair, 1, lanes_per_value));
    const float min_pair = __fadd_rn(minimum_terms, __shfl_xor_sync(mask, minimum_terms, 2, lanes_per_value));
    const float min_total = __fadd_rn(min_pair, __shfl_xor_sync(mask, min_pair, 1, lanes_per_value));
    if (lane == 0) result[idx] = __fadd_rn(dot_total, min_total);
}

}  // namespace

void ggml_cuda_swiglu_expert_cpu_order(ggml_backend_cuda_context & ctx, ggml_tensor * dst) {
    const auto * gate = dst->src[0];
    const auto * up = dst->src[1];
    GGML_ASSERT(ggml_cuda_uses_expert_cpu_order(gate) && ggml_cuda_uses_expert_cpu_order(up));
    GGML_ASSERT(ggml_get_op_params_i32(dst, 1) == 0 && gate->src[1] == up->src[1] && gate->src[2] == up->src[2]);
    GGML_ASSERT(ggml_are_same_shape(dst, gate) && ggml_are_same_shape(dst, up));
    const bool compact = ggml_cuda_uses_compact_experts(gate);
    GGML_ASSERT(compact == ggml_cuda_uses_compact_experts(up));
    GGML_ASSERT(gate->src[0]->ne[2] == up->src[0]->ne[2]);
    GGML_ASSERT(said_expert_index::layout(compact, gate->src[0]->ne[2], dst->ne[1]));
    GGML_ASSERT(dst->ne[0] == 512 && dst->ne[3] == 1);
    const auto buft = ggml_backend_cuda_buffer_type(ctx.device);
    for (const ggml_tensor * tensor : {gate, up, static_cast<const ggml_tensor *>(dst)}) {
        GGML_ASSERT(tensor->type == GGML_TYPE_F32 && ggml_is_contiguous(tensor));
        GGML_ASSERT(tensor->buffer && tensor->buffer->buft == buft);
    }
    static const bool reported = [] {
        GGML_LOG_INFO("[said-cuda-order] avx2_swiglu=active\n");
        return true;
    }();
    (void) reported;
    constexpr int threads = 256;
    const int64_t count = ggml_nelements(dst);
    GGML_ASSERT(count > 0 && count <= INT_MAX);
    swiglu_cpu_order<<<(count + threads - 1) / threads, threads, 0, ctx.stream()>>>(
        static_cast<const float *>(gate->data), static_cast<const float *>(up->data),
        static_cast<float *>(dst->data), int(count));
    CUDA_CHECK(cudaGetLastError());
}

void ggml_cuda_mul_mat_id_expert_cpu_order(ggml_backend_cuda_context & ctx, ggml_tensor * dst) {
    const auto * weights = dst->src[0];
    const auto * input = dst->src[1];
    const auto * routes = dst->src[2];
    const bool compact = ggml_cuda_uses_compact_experts(dst);
    GGML_ASSERT(said_expert_index::layout(compact, weights->ne[2], routes->ne[0]));
    GGML_ASSERT(weights->type == GGML_TYPE_Q4_K && weights->ne[3] == 1);
    GGML_ASSERT(input->type == GGML_TYPE_F32 && dst->type == GGML_TYPE_F32 && routes->type == GGML_TYPE_I32);
    GGML_ASSERT(ggml_is_contiguous(weights) && ggml_is_contiguous(input) &&
                ggml_is_contiguous(routes) && ggml_is_contiguous(dst));
    GGML_ASSERT(weights->buffer && weights->buffer->buft == ggml_backend_cuda_buffer_type(ctx.device));
    GGML_ASSERT(routes->ne[2] == 1 && routes->ne[3] == 1 &&
                input->ne[2] == routes->ne[1] && input->ne[3] == 1);
    GGML_ASSERT((weights->ne[0] == 2048 && weights->ne[1] == 512 && input->ne[1] == 1) ||
                (weights->ne[0] == 512 && weights->ne[1] == 2048 && input->ne[1] == routes->ne[0]));
    GGML_ASSERT(input->ne[0] == weights->ne[0] && dst->ne[0] == weights->ne[1] &&
                dst->ne[1] == routes->ne[0] && dst->ne[2] == routes->ne[1] && dst->ne[3] == 1);
    const int64_t input_count = ggml_nelements(input);
    const int64_t total = ggml_nelements(dst);
    GGML_ASSERT(input_count > 0 && input_count <= INT_MAX && total > 0 && total <= (INT_MAX - 128) / 8);

    static const bool reported = [] {
        GGML_LOG_INFO("[said-cuda-order] q4_k_q8_k=active\n");
        return true;
    }();
    (void) reported;
    ggml_cuda_pool_alloc<block_q8_K> activation(ctx.pool(), input_count / QK_K);
    auto stream = ctx.stream();
    quantize_cpu_order<<<input_count / QK_K, QK_K, 0, stream>>>(
        static_cast<const float *>(input->data), activation.get());
    CUDA_CHECK(cudaGetLastError());
    constexpr int threads = 128;
    const auto launch = [&](auto mode) {
        projection_cpu_order<decltype(mode)::value><<<(total * 8 + threads - 1) / threads, threads, 0, stream>>>(
            static_cast<const block_q4_K *>(weights->data), activation.get(), static_cast<const int32_t *>(routes->data),
            static_cast<float *>(dst->data), int(weights->ne[1]), int(weights->ne[0] / QK_K), int(input->ne[1]),
            int(total), int(routes->ne[0]), int(weights->ne[2]));
    };
    if (compact) launch(std::true_type{});
    else launch(std::false_type{});
    CUDA_CHECK(cudaGetLastError());
}

#else

void ggml_cuda_swiglu_expert_cpu_order(ggml_backend_cuda_context &, ggml_tensor *) {
    GGML_ABORT("Drama 3 CPU expert order requires NVIDIA CUDA");
}

void ggml_cuda_mul_mat_id_expert_cpu_order(ggml_backend_cuda_context &, ggml_tensor *) {
    GGML_ABORT("Drama 3 CPU expert order requires NVIDIA CUDA");
}

#endif
