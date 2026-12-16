#pragma once

#include <ggml-backend.h>
#include <ggml-alloc.h>
#include <array>
#include <cmath>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <vector>
#include <utility>

#include "expert_partition.h"
#include "lane_follower_worker.h"
#include "../../../external/ggml/src/ggml-cuda/expert-slots.h"

namespace said_placement {

// A lane owns one buffer shared across its slot counts and layers. Its backend
// must outlive the graphs and must not be used by a second lane concurrently.
class CompactWorkspace {
    friend class CompactProjection;
    using Buffer = std::unique_ptr<ggml_backend_buffer,decltype(&ggml_backend_buffer_free)>;
    Buffer storage_{nullptr,ggml_backend_buffer_free};
    ggml_backend_t backend_;
    std::mutex mutex_;
public:
    CompactWorkspace(ggml_backend_t backend,size_t bytes) : backend_(backend) {
        if (!backend || !bytes) throw std::invalid_argument("empty compact workspace");
        auto * buft=ggml_backend_get_default_buffer_type(backend);
        if (bytes>ggml_backend_buft_get_max_size(buft))
            throw std::runtime_error("compact workspace exceeds backend limit");
        storage_.reset(ggml_backend_buft_alloc_buffer(buft,bytes));
        if (!storage_ || tensor_bytes()!=bytes) throw std::runtime_error("compact workspace allocation mismatch");
    }

    ggml_backend_t backend() const { return backend_; }
    size_t tensor_bytes() const { return ggml_backend_buffer_get_size(storage_.get()); }
};

// Opt-in, single-lane projection for a fixed number of compact slots.
// The caller owns the backend and three resident banks. Reuse this graph
// only after the previous invocation completes. No allocation for zero slots.
class CompactProjection {
    using Context = std::unique_ptr<ggml_context,decltype(&ggml_free)>;
    std::shared_ptr<CompactWorkspace> workspace_;
    Context ctx_{nullptr,ggml_free};
    size_t need_=0;
    ggml_backend_t backend_;
    ggml_tensor * x_;
    ggml_tensor * ids_;
    ggml_tensor * out_;
    ggml_cgraph * graph_;
    int slots_;
    int count_;
public:
    using Bank=std::array<ggml_tensor *,3>;
    static void validate(const Bank & bank,int count) {
        for (size_t i=0;i<bank.size();++i) {
            const auto * w=bank[i];
            if (!w || !w->data || !w->buffer || !ggml_is_contiguous(w) || w->type!=GGML_TYPE_Q4_K ||
                w->ne[0]!=(i==2?512:2048) || w->ne[1]!=(i==2?2048:512) ||
                w->ne[2]!=count || w->ne[3]!=1 || w->nb[2]!=ExpertPartition::slice_bytes)
                throw std::invalid_argument("incompatible compact weight bank");
            for (size_t j=0;j<i;++j) if (bank[j]->data==w->data)
                throw std::invalid_argument("duplicate compact bank");
        }
    }
private:
    // Build the same descriptors for preflight as for actual execution.
    CompactProjection(ggml_backend_t backend, const Bank & bank, int slots)
        : backend_(backend), slots_(slots) {
        if (!backend || !bank[0] || !said_expert_index::layout(true,bank[0]->ne[2],slots))
            throw std::invalid_argument("invalid compact projection");
        count_=int(bank[0]->ne[2]);
        auto * buft=ggml_backend_get_default_buffer_type(backend);
        validate(bank,count_);
        constexpr size_t nodes=32;
        ctx_.reset(ggml_init({ggml_graph_overhead_custom(nodes,false)+6*ggml_tensor_overhead(),nullptr,true}));
        if (!ctx_) throw std::bad_alloc();
        auto * c=ctx_.get();
        x_=ggml_new_tensor_3d(c,GGML_TYPE_F32,2048,1,1);
        ids_=ggml_new_tensor_2d(c,GGML_TYPE_I32,slots,1);
        ggml_set_input(x_);
        ggml_set_input(ids_);
        auto * gate=ggml_mul_mat_id(c,bank[0],x_,ids_);
        auto * up=ggml_mul_mat_id(c,bank[1],x_,ids_);
        auto * activated=ggml_swiglu_split(c,gate,up);
        out_=ggml_mul_mat_id(c,bank[2],activated,ids_);
        for (auto * t : {gate,up,out_}) ggml_set_name(t,said_expert_index::compact_name);
        ggml_set_name(activated,"fish_drama3:q4k_cpu_swiglu");
        ggml_set_output(out_);
        graph_=ggml_new_graph_custom(c,nodes,false);
        ggml_build_forward_expand(graph_,out_);
        need_=ggml_backend_alloc_ctx_tensors_from_buft_size(c,buft);
        if (!need_) throw std::runtime_error("invalid compact projection size");
    }

public:
    static size_t required(ggml_backend_t backend,const Bank & host) {
        size_t peak=0;
        for (int slots=1;slots<=ExpertPartition::slots;++slots)
            peak=std::max(peak,CompactProjection(backend,host,slots).need_);
        return peak;
    }

    CompactProjection(std::shared_ptr<CompactWorkspace> workspace,const Bank & bank,int slots)
        : CompactProjection(workspace ? workspace->backend_ : nullptr,bank,slots) {
        workspace_=std::move(workspace);
        auto * buffer=workspace_->storage_.get();
        auto * buft=ggml_backend_get_default_buffer_type(backend_);
        for (auto * w : bank)
            // A CPU buffer wrapped around a mapped address has a distinct
            // buffer type. Device banks still require the exact device type.
            if (w->buffer==buffer || (ggml_backend_buffer_get_type(w->buffer)!=buft &&
                !(buft==ggml_backend_cpu_buffer_type() && ggml_backend_buffer_is_host(w->buffer) &&
                  ggml_backend_supports_buft(backend_,ggml_backend_buffer_get_type(w->buffer)))))
                throw std::invalid_argument("incompatible compact bank storage");
        if (need_>workspace_->tensor_bytes()) throw std::runtime_error("compact graph tensor budget exceeded");
        std::lock_guard<std::mutex> guard(workspace_->mutex_);
        auto alloc=ggml_tallocr_new(buffer);
        if (alloc.offset!=0) throw std::runtime_error("misaligned compact workspace");
        for (auto * t=ggml_get_first_tensor(ctx_.get());t;t=ggml_get_next_tensor(ctx_.get(),t)) {
            const size_t bytes=ggml_backend_buffer_get_alloc_size(buffer,t);
            const size_t left=need_-alloc.offset;
            if (bytes>left || (alloc.alignment-bytes%alloc.alignment)%alloc.alignment>left-bytes ||
                ggml_tallocr_alloc(&alloc,t)!=GGML_STATUS_SUCCESS)
                throw std::runtime_error("compact tensor allocation mismatch");
            if (t->op!=GGML_OP_NONE && !ggml_backend_supports_op(backend_,t))
                throw std::runtime_error("unsupported compact projection");
        }
        if (alloc.offset!=need_) throw std::runtime_error("compact tensor size mismatch");
    }

    size_t tensor_bytes() const {return need_;}

    std::vector<float> run(const ExpertPartition::Group & group, const std::vector<float> & input) {
        std::vector<float> result;
        run_into(group,input,result);
        return result;
    }

    void run_into(const ExpertPartition::Group & group,const std::vector<float> & input,
                  std::vector<float> & result) {
        if (&input==&result || group.count!=slots_ || input.size()!=2048)
            throw std::invalid_argument("invalid compact projection shape");
        for (int i=0;i<slots_;++i)
            if (!said_expert_index::valid(group.ids[i],count_)) throw std::invalid_argument("unmapped compact expert");
        for (float v : input) if (!std::isfinite(v)) throw std::invalid_argument("nonfinite compact input");
        std::lock_guard<std::mutex> guard(workspace_->mutex_);
        ggml_backend_tensor_set(x_,input.data(),0,ggml_nbytes(x_));
        ggml_backend_tensor_set(ids_,group.ids.data(),0,ggml_nbytes(ids_));
        if (ggml_backend_graph_compute(backend_,graph_)!=GGML_STATUS_SUCCESS)
            throw std::runtime_error("compact projection failed");
        result.resize(2048*slots_);
        ggml_backend_tensor_get(out_,result.data(),0,ggml_nbytes(out_));
        for (float v : result) if (!std::isfinite(v)) throw std::runtime_error("nonfinite compact output");
    }
};

// Bind every planned layer in one transaction. Host weights must remain
// immutable throughout loading. A successful byte check does not establish
// physical VRAM residency, which still requires independent admission.
class CompactWeights {
public:
    using Layers=std::array<CompactProjection::Bank,ExpertPartition::layers>;
private:
    std::unique_ptr<ggml_context,decltype(&ggml_free)> ctx_{nullptr,ggml_free};
    std::unique_ptr<ggml_backend_buffer,decltype(&ggml_backend_buffer_free)> buffer_{nullptr,ggml_backend_buffer_free};
    Layers layers_{};
    CompactWeights()=default;
    friend struct CompactLanes;
    static std::unique_ptr<CompactWeights> load(ggml_backend_t backend,const ExpertPartition & plan,
                                                const Layers & host) {
        if (!backend || !plan.bytes() || plan.total_bytes()==plan.bytes())
            throw std::invalid_argument("missing compact execution plan");
        auto * buft=ggml_backend_get_default_buffer_type(backend);
        if (uint64_t(plan.bytes())>ggml_backend_buft_get_max_size(buft)) return nullptr;
        std::unique_ptr<CompactWeights> out(new CompactWeights());
        out->ctx_.reset(ggml_init({3*ExpertPartition::layers*ggml_tensor_overhead(),nullptr,true}));
        auto * ctx=out->ctx_.get();
        if (!ctx) return nullptr;
        for (int l=0;l<ExpertPartition::layers;++l) {
            if (!plan.has_bank(l)) continue;
            const auto & ids=plan.originals(l);
            CompactProjection::validate(host[l],ExpertPartition::experts);
            for (size_t j=0;j<3;++j) {
                auto * w=host[l][j];
                if (!ggml_backend_buffer_is_host(w->buffer))
                    throw std::invalid_argument("compact source must be host accessible");
                out->layers_[l][j]=ggml_new_tensor_3d(ctx,w->type,w->ne[0],w->ne[1],ids.size());
            }
        }
        const size_t bytes=size_t(plan.bytes());
        if (ggml_backend_alloc_ctx_tensors_from_buft_size(ctx,buft)!=bytes) return nullptr;
        std::vector<unsigned char> check(ExpertPartition::slice_bytes);
        out->buffer_.reset(ggml_backend_alloc_ctx_tensors_from_buft(ctx,buft));
        auto * buffer=out->buffer_.get();
        if (!buffer || ggml_backend_buffer_get_size(buffer)!=bytes) return nullptr;
        ggml_backend_buffer_set_usage(buffer,GGML_BACKEND_BUFFER_USAGE_WEIGHTS);
        for (int l=0;l<ExpertPartition::layers;++l) {
            if (!plan.has_bank(l)) continue;
            const auto & ids=plan.originals(l);
            for (size_t j=0;j<3;++j) {
                auto * dest=out->layers_[l][j];
                if (dest->nb[2]!=check.size()) return nullptr;
                const auto * src=static_cast<const unsigned char *>(host[l][j]->data);
                for (size_t i=0;i<ids.size();++i) {
                    const auto * slice=src+size_t(ids[i])*check.size();
                    ggml_backend_tensor_set(dest,slice,i*check.size(),check.size());
                    ggml_backend_tensor_get(dest,check.data(),i*check.size(),check.size());
                    if (std::memcmp(check.data(),slice,check.size()))
                        throw std::runtime_error("compact weight transfer mismatch");
                }
            }
        }
        return out;
    }
public:
    const CompactProjection::Bank & at(int layer) const { return layers_.at(layer); }
};

// Prepare the two tensor workspaces together before exposing either lane.
// A missing scratch bound or insufficient headroom yields no acceleration.
// Weight allocation and final device-residency checks remain separate.
struct CompactLanes {
    ExpertPartition plan;
    std::array<std::shared_ptr<CompactWorkspace>,2> workspaces;

    std::unique_ptr<CompactWeights> weights;
    // Each graph binds its weights at construction. Slot count alone cannot
    // identify the graph when two layers have the same number of local hits.
    struct GraphEntry {
        std::once_flag initialized;
        std::unique_ptr<CompactProjection> graph;
    };
    using Graphs=std::array<std::array<GraphEntry,ExpertPartition::slots>,ExpertPartition::layers>;
    std::array<Graphs,2> graphs{};
    // Each cache belongs to one lane and a fixed bank per layer.
    static void project(Graphs & cache,const std::shared_ptr<CompactWorkspace> & workspace,
                                      const CompactProjection::Bank & bank,int layer,
                                      const ExpertPartition::Group & group,const std::vector<float> & input,
                                      std::vector<float> & result) {
        auto & entry=cache.at(layer).at(group.count-1);
        std::call_once(entry.initialized,[&]{
            entry.graph=std::make_unique<CompactProjection>(workspace,bank,group.count);
        });
        entry.graph->run_into(group,input,result);
    }
    // A scratch pair is exclusive to its lane until both computations drain.
    struct Scratch {
        std::mutex mutex;
        std::vector<float> local,remote;
        Scratch() {
            local.reserve(2048*ExpertPartition::slots);
            remote.reserve(2048*ExpertPartition::slots);
        }
    };
    std::array<Scratch,2> scratch{};
    std::array<std::unique_ptr<LaneFollowerWorker>,2> workers{};

    // Accept only the original router IDs. Local indices and scatter order
    // stay paired with the same plan and layer for the duration of this call.
    template<class HostProjection>
    std::vector<float> run(size_t lane,int layer,
                           const std::array<int32_t,ExpertPartition::slots> & ids,
                           const std::vector<float> & input,HostProjection && host) {
        std::vector<float> out(2048*ExpertPartition::slots);
        run_into(lane,layer,ids,input,out,[&](int l,const auto & group,const auto & x,auto & dest){
            const auto part=host(l,group,x);
            dest.assign(part.begin(),part.end());
        });
        return out;
    }

private:
    friend class MappedProjection;
    // The host callback must overwrite all selected slots or throw.
    // The caller supplies distinct output storage for concurrent calls.
    template<class HostProjection>
    void run_into(size_t lane,int layer,const std::array<int32_t,ExpertPartition::slots> & ids,
                  const std::vector<float> & input,std::vector<float> & out,HostProjection && host) {
        if (!weights || lane>=graphs.size() || input.size()!=2048 || out.size()!=2048*ExpertPartition::slots)
            throw std::invalid_argument("invalid compact dispatch");
        for (float v : input) if (!std::isfinite(v)) throw std::invalid_argument("nonfinite dispatch input");
        const auto route=plan.route(layer,ids);
        auto & buffers=scratch[lane];
        std::lock_guard<std::mutex> guard(buffers.mutex);
        auto & local=buffers.local;
        auto & remote=buffers.remote;
        for (const auto & pair : scratch)
            if (&out==&pair.local || &out==&pair.remote || &input==&pair.local || &input==&pair.remote)
                throw std::invalid_argument("aliased dispatch scratch");
        if (!route.host.count) local.clear();
        if (!route.compact.count) remote.clear();
        const auto compute_compact=[&] {
            project(graphs[lane],workspaces[lane],weights->at(layer),layer,route.compact,input,remote);
        };
        const auto compute_host=[&] { host(layer,route.host,input,local); };
        if (route.host.count && route.compact.count && workers[lane]) {
            run_pair(*workers[lane],compute_host,compute_compact);
        } else {
            if (route.compact.count) compute_compact();
            if (route.host.count) compute_host();
        }
        ExpertPartition::restore_into(route,local,remote,out);
    }
public:
    // Keep the returned owner alive until all graphs using its tensors are gone.
    static std::unique_ptr<CompactLanes> load(
        const std::array<ggml_backend_t,2> & backends,const CompactWeights::Layers & host,
        int64_t count,const std::vector<char> & mask,int64_t cuda_layer,
        ExpertPartition::Budget budget,std::vector<ExpertPartition::Candidate> ranking,bool overlap=false) {
        if (ranking.empty()) return nullptr;
        const int first=ranking.front().layer;
        if (first<0 || first>=ExpertPartition::layers) throw std::invalid_argument("invalid compact layer");
        auto result=prepare(backends,host[first],count,mask,cuda_layer,budget,std::move(ranking));
        if (!result) return nullptr;
        result->weights=CompactWeights::load(backends[0],result->plan,host);
        if (!result->weights) return nullptr;
        if (overlap) for (auto & worker : result->workers)
            worker=std::make_unique<LaneFollowerWorker>();
        return result;
    }

    static std::unique_ptr<CompactLanes> prepare(
        const std::array<ggml_backend_t,2> & backends, const CompactProjection::Bank & host,
        int64_t count, const std::vector<char> & mask, int64_t cuda_layer,
        ExpertPartition::Budget budget, std::vector<ExpertPartition::Candidate> ranking) {
        if (!backends[0] || !backends[1] || backends[0]==backends[1])
            throw std::invalid_argument("compact lanes require two independent backends");
        auto * buft=ggml_backend_get_default_buffer_type(backends[0]);
        if (buft!=ggml_backend_get_default_buffer_type(backends[1]))
            throw std::invalid_argument("compact lanes require a shared bank device");
        const auto peak=CompactProjection::required(backends[0],host);
        if (!peak || peak>INT64_MAX || peak>ggml_backend_buft_get_max_size(buft))
            return nullptr;
        budget.lanes=2;
        budget.tensors_per_lane=int64_t(peak);
        budget.alignment=int64_t(ggml_backend_buft_get_alignment(buft));
        ExpertPartition plan(count,mask,cuda_layer,budget,std::move(ranking));
        if (!plan.bytes()) return nullptr;
        std::unique_ptr<CompactLanes> result(new CompactLanes{std::move(plan),{},nullptr});
        for (size_t i=0;i<backends.size();++i)
            result->workspaces[i]=std::make_shared<CompactWorkspace>(backends[i],peak);
        return result;
    }
};
} // namespace said_placement
