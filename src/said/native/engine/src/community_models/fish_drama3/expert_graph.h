#pragma once

#include <ggml.h>

namespace said_placement {

struct ExpertRouteGraph {
    ggml_tensor * ids;
    ggml_tensor * selected;
};

// Shared by the decoder and the isolated split-projection check. Keep graph
// construction order and the original normalization and reduction operators.
inline ExpertRouteGraph route_graph(ggml_context * ctx,ggml_tensor * router,ggml_tensor * hidden,
                                    int64_t experts,int64_t top,int64_t steps) {
    auto * logits=ggml_mul_mat(ctx,router,hidden);
    auto * probabilities=ggml_soft_max(ctx,logits);
    auto * ids=ggml_top_k(ctx,probabilities,top);
    auto * selected=ggml_get_rows(ctx,ggml_reshape_3d(ctx,probabilities,1,experts,steps),ids);
    selected=ggml_reshape_2d(ctx,selected,top,steps);
    selected=ggml_div(ctx,selected,ggml_sum_rows(ctx,selected));
    return {ids,selected};
}

inline ggml_tensor * reduce_graph(ggml_context * ctx,ggml_tensor * output,ggml_tensor * selected,
                                  int64_t hidden,int64_t top,int64_t steps) {
    auto * scale=ggml_reshape_3d(ctx,selected,1,top,steps);
    output=ggml_mul(ctx,output,scale);
    output=ggml_cont(ctx,ggml_permute(ctx,output,1,0,2,3));
    return ggml_reshape_2d(ctx,ggml_sum_rows(ctx,output),hidden,steps);
}

} // namespace said_placement
