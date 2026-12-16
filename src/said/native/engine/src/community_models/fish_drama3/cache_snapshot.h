#pragma once

#include <ggml-backend.h>
#include <array>
#include <cstdint>
#include <exception>
#include <thread>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <vector>

// The backbone and tower use the same raw snapshot format: allocated tensors
// in context order, with no allocator padding or unallocated descriptors.
namespace drama3_cache {

template<class Visit>
inline size_t walk(ggml_context * ctx,Visit visit) {
    size_t offset=0;
    for (auto * t=ggml_get_first_tensor(ctx);t;t=ggml_get_next_tensor(ctx,t)) {
        if (!t->buffer) continue;
        const size_t bytes=ggml_nbytes(t);
        if (bytes>std::numeric_limits<size_t>::max()-offset)
            throw std::overflow_error("Drama 3 cache byte count overflow");
        visit(t,offset,bytes);
        offset+=bytes;
    }
    return offset;
}

inline size_t size(ggml_context * ctx) {
    return walk(ctx,[](ggml_tensor *,size_t,size_t){});
}

inline void save(ggml_context * ctx,std::vector<uint8_t> & state) {
    // Resize once before reading. Reuse an existing prompt allocation.
    state.resize(size(ctx));
    try {
        walk(ctx,[&](ggml_tensor * t,size_t offset,size_t bytes) {
            ggml_backend_tensor_get(t,state.data()+offset,0,bytes);
        });
    } catch (...) {
        state.clear();
        throw;
    }
}

inline void restore(ggml_context * ctx,const std::vector<uint8_t> & state) {
    // No writes until the entire layout fits exactly, including the final tensor.
    if (size(ctx)!=state.size()) throw std::runtime_error("Drama 3 cache snapshot size mismatch");
    walk(ctx,[&](ggml_tensor * t,size_t offset,size_t bytes) {
        ggml_backend_tensor_set(t,state.data()+offset,0,bytes);
    });
}

inline void restore_steps(ggml_context * ctx,const std::vector<uint8_t> & state,int64_t steps,int64_t capacity) {
    if (steps<0 || steps>capacity) throw std::runtime_error("Drama 3 invalid backbone snapshot position");
    restore(ctx,state);
}

// All independently scheduled lanes must have returned before a failing
// step can release its graph, including when a thread cannot be started.
template<class Compute>
inline void independent_lanes(size_t count,Compute compute) {
    if (!count || count>16) throw std::invalid_argument("invalid Drama 3 lane count");
    std::array<std::exception_ptr,16> errors{};
    std::vector<std::thread> workers;
    workers.reserve(count-1);
    auto invoke=[&](size_t lane) {
        try {
            if (compute(lane)!=GGML_STATUS_SUCCESS)
                throw std::runtime_error("Drama 3 backbone batch lane compute failed");
        } catch (...) { errors[lane]=std::current_exception(); }
    };
    try {
        for (size_t lane=1;lane<count;++lane) workers.emplace_back(invoke,lane);
        invoke(0);
    } catch (...) {
        for (auto & thread : workers) thread.join();
        throw;
    }
    for (auto & thread : workers) thread.join();
    for (const auto & error : errors) if (error) std::rethrow_exception(error);
}

// Include readback and route validation in the same commit boundary.
template<class Run,class Invalidate>
inline void advance(int64_t & steps,Run run,Invalidate invalidate) {
    try { run(); }
    catch (...) {
        steps=0;
        invalidate();
        throw;
    }
    ++steps;
}

} // namespace drama3_cache
