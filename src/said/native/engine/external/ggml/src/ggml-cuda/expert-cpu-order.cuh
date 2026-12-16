#pragma once

#include "common.cuh"
#include "expert-slots.h"
#include <cstring>

inline bool ggml_cuda_uses_compact_experts(const ggml_tensor * tensor) {
    return tensor && tensor->op == GGML_OP_MUL_MAT_ID &&
           std::strcmp(tensor->name, said_expert_index::compact_name) == 0;
}

inline bool ggml_cuda_uses_expert_cpu_order(const ggml_tensor * tensor) {
    return tensor && tensor->op == GGML_OP_MUL_MAT_ID &&
           (std::strcmp(tensor->name, "fish_drama3:q4k_cpu_order") == 0 ||
            ggml_cuda_uses_compact_experts(tensor));
}

void ggml_cuda_mul_mat_id_expert_cpu_order(ggml_backend_cuda_context & ctx, ggml_tensor * dst);
void ggml_cuda_swiglu_expert_cpu_order(ggml_backend_cuda_context & ctx, ggml_tensor * dst);
