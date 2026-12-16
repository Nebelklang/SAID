#pragma once

#include "mapped_experts.h"
#include <exception>
#include <limits>

namespace said_placement {

// CPU-only GGML entry point. The caller owns a different bridge per lane
// and keeps it alive until its graph is destroyed. No nested OpenMP team
// on the scheduler thread. Errors never unwind through GGML's C callbacks.
class MappedGraph {
    MappedProjection & projection_;
    const size_t lane_;
    LaneFollowerWorker worker_;
    std::vector<float> input_,output_;
    struct Node { MappedGraph * owner; int layer; ggml_tensor * output=nullptr; };
    std::array<Node,ExpertPartition::layers> nodes_{};
    std::exception_ptr failure_;
    std::array<bool,ExpertPartition::layers> visited_{};
    int expected_=0,completed_=0;
    bool armed_=false;

    static bool valid(const ggml_tensor * t,ggml_type type,int width,int height) {
        return t && t->type==type && t->ne[0]==width && t->ne[1]==height &&
               t->ne[2]==1 && t->ne[3]==1 && ggml_is_contiguous(t);
    }

    static void project(ggml_tensor * dst,int ith,int nth,void * opaque) noexcept {
        // GGML reports the graph team's nth even with n_tasks=1.
        // Only its leader may dispatch the projection.
        if (ith!=0) return;
        auto & node=*static_cast<Node *>(opaque);
        auto & state=*node.owner;
        try {
            auto * x=dst->src[0];
            auto * top=dst->src[1];
            if (nth<1 || !state.armed_ || state.visited_[node.layer] ||
                !valid(x,GGML_TYPE_F32,2048,1) || !valid(top,GGML_TYPE_I32,8,1) ||
                !valid(dst,GGML_TYPE_F32,2048,8))
                throw std::logic_error("invalid mapped node execution");
            for (auto * t : {x,top,dst})
                if (!t->data || (t->buffer && !ggml_backend_buffer_is_host(t->buffer)))
                    throw std::logic_error("mapped node requires CPU tensors");
            if (!state.failure_) {
                std::array<int32_t,8> ids;
                std::memcpy(ids.data(),top->data,sizeof(ids));
                std::memcpy(state.input_.data(),x->data,ggml_nbytes(x));
                state.worker_.submit(LaneFollowerWorker::Task([&]{
                    state.projection_.run_into(state.lane_,node.layer,ids,state.input_,state.output_);
                })).get();
                std::memcpy(dst->data,state.output_.data(),ggml_nbytes(dst));
                state.visited_[node.layer]=true;
                ++state.completed_;
                return;
            }
        } catch (...) {
            if (!state.failure_) state.failure_=std::current_exception();
        }
        if (dst->data && (!dst->buffer || ggml_backend_buffer_is_host(dst->buffer)))
            std::fill_n(static_cast<float *>(dst->data),ggml_nelements(dst),std::numeric_limits<float>::quiet_NaN());
    }
public:
    MappedGraph(MappedProjection & projection,size_t lane)
        : projection_(projection),lane_(lane),input_(2048),output_(2048*8) {
        if (lane>=2) throw std::invalid_argument("invalid mapped lane");
    }

    ggml_tensor * bind(ggml_context * ctx,int layer,ggml_tensor * hidden,ggml_tensor * ids) {
        if (!ctx || armed_ || !valid(hidden,GGML_TYPE_F32,2048,1) || !valid(ids,GGML_TYPE_I32,8,1))
            throw std::invalid_argument("invalid mapped node binding");
        auto & node=nodes_.at(layer);
        if (node.owner) throw std::invalid_argument("duplicate mapped layer");
        node={this,layer};
        ++expected_;
        ggml_tensor * args[]={hidden,ids};
        node.output=ggml_custom_4d(ctx,GGML_TYPE_F32,2048,8,1,1,args,2,project,1,&node);
        return node.output;
    }

    void pin(ggml_backend_sched_t scheduler,ggml_backend_t cpu) const {
        if (!scheduler || !cpu || !ggml_backend_is_cpu(cpu) || !expected_)
            throw std::invalid_argument("missing mapped CPU scheduler");
        for (const auto & node : nodes_) if (node.output)
            ggml_backend_sched_set_tensor_backend(scheduler,node.output,cpu);
    }

    void verify(ggml_backend_sched_t scheduler,ggml_backend_t cpu) const {
        for (const auto & node : nodes_) if (node.output &&
            ggml_backend_sched_get_tensor_backend(scheduler,node.output)!=cpu)
            throw std::runtime_error("mapped node assigned to wrong backend");
    }

    template<class Compute>
    void compute(Compute && execute) {
        if (!expected_ || armed_) throw std::logic_error("invalid mapped graph lifecycle");
        visited_.fill(false);
        completed_=0;
        failure_=nullptr;
        armed_=true;
        ggml_status status;
        try { status=execute(); }
        catch (...) { armed_=false; throw; }
        armed_=false;
        if (failure_) std::rethrow_exception(failure_);
        if (status!=GGML_STATUS_SUCCESS || completed_!=expected_)
            throw std::runtime_error("incomplete mapped graph");
    }
};

} // namespace said_placement
