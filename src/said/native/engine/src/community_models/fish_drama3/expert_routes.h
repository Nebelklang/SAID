#pragma once

#include <ggml-backend.h>
#include <algorithm>
#include <cstdint>
#include <stdexcept>
#include <vector>

namespace said_placement {

// Collect after all graphs finish. Validate a whole step before publishing
// output or incrementing any layer, even in statistics-only mode.
inline void collect_routes(const std::vector<ggml_tensor *> & tensors,
        size_t graphs, int64_t rows, int64_t layers, int64_t experts, int64_t top_k,
        std::vector<int32_t> * routes, bool count,
        std::vector<std::vector<int64_t>> & counts, std::vector<int64_t> & unions, int64_t & steps) {
    if (!graphs || rows<=0 || layers<=0 || top_k<=0 || top_k>experts ||
        experts>INT32_MAX || (graphs!=1 && graphs!=size_t(rows)) ||
        tensors.size()%graphs || tensors.size()/graphs!=size_t(layers) ||
        size_t(rows)>SIZE_MAX/size_t(top_k)/size_t(layers)/sizeof(int32_t))
        throw std::runtime_error("Drama 3 invalid expert route dimensions");
    const auto rows_per_graph=rows/int64_t(graphs);
    const auto width=size_t(rows_per_graph)*size_t(top_k);
    std::vector<int32_t> ordered(tensors.size()*width);
    std::vector<char> seen(size_t(experts),0);
    for (size_t layer=0;layer<size_t(layers);++layer) {
        for (size_t graph=0;graph<graphs;++graph) {
            const auto * t=tensors[graph*size_t(layers)+layer];
            if (!t || !t->buffer || !t->data || t->type!=GGML_TYPE_I32 ||
                !ggml_is_contiguous(t) || t->ne[0]!=top_k || t->ne[1]!=rows_per_graph ||
                t->ne[2]!=1 || t->ne[3]!=1)
                throw std::runtime_error("Drama 3 unexpected expert route tensor layout");
            auto * ids=ordered.data()+(layer*graphs+graph)*width;
            ggml_backend_tensor_get(t,ids,0,width*sizeof(int32_t));
            for (size_t i=0;i<width;++i) {
                if (i%size_t(top_k)==0) std::fill(seen.begin(),seen.end(),0);
                const auto id=ids[i];
                if (id<0 || id>=experts || seen[id]) throw std::runtime_error("Drama 3 invalid Top-K expert ID");
                seen[id]=1;
            }
        }
    }
    if (count) {
        if (counts.empty() && unions.empty() && !steps) {
            std::vector<std::vector<int64_t>> initial(size_t(layers),std::vector<int64_t>(size_t(experts),0));
            unions.assign(size_t(layers),0);
            counts.swap(initial);
        }
        if (counts.size()!=size_t(layers) || unions.size()!=size_t(layers) ||
            std::any_of(counts.begin(),counts.end(),[&](const auto & v){return v.size()!=size_t(experts);}))
            throw std::runtime_error("Drama 3 incompatible route counters");
        for (size_t layer=0;layer<size_t(layers);++layer) {
            std::fill(seen.begin(),seen.end(),0);
            for (size_t i=0;i<graphs*width;++i) {
                const auto id=ordered[layer*graphs*width+i];
                ++counts[layer][id];
                if (!seen[id]) ++unions[layer];
                seen[id]=1;
            }
        }
        ++steps;
    }
    if (routes) routes->swap(ordered);
}
} // namespace said_placement
