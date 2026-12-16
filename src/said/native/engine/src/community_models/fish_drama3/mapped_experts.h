#pragma once

#include "compact_projection.h"
#include "engine/framework/assets/tensor_source.h"
#include "engine/framework/io/binary.h"

#include "ggml-cpu.h"
#include <string>

namespace said_placement {

// Audit the live tensor source, never reopen a pathname. The caller retains
// the weight stores and their mapped leases for the lifetime of these views.
class MappedExperts {
    const engine::assets::TensorSource & source_;
    const std::string root_;
    CompactWeights::Layers banks_{};
public:
    MappedExperts(const engine::assets::TensorSource & source,std::string root)
        : source_(source),root_(std::move(root)) {}

    void bind(int layer,const CompactProjection::Bank & bank) {
        using engine::assets::TensorStorageType;
        if (layer<0 || layer>=ExpertPartition::layers || banks_[layer][0])
            throw std::invalid_argument("invalid or duplicate mapped layer");
        CompactProjection::validate(bank,ExpertPartition::experts);
        const auto prefix=root_+".layers."+std::to_string(layer)+".mlp.experts.";
        constexpr const char * names[]={"gate_proj.weight","up_proj.weight","down_proj.weight"};
        for (size_t j=0;j<bank.size();++j) {
            const auto * w=bank[j];
            const auto range=source_.mapped_tensor_range(prefix+names[j],TensorStorageType::Native,
                                                         {w->ne[2],w->ne[1],w->ne[0]});
            if (w->view_src || !ggml_backend_buffer_is_host(w->buffer) || !range || !range->storage ||
                !range->storage->is_mapped() || range->offset>range->storage->size() ||
                range->bytes>range->storage->size()-range->offset || range->bytes!=ggml_nbytes(w) ||
                range->storage->data()+range->offset!=w->data)
                throw std::invalid_argument("unverified mapped Q4 expert "+prefix+names[j]);
            // Compare against earlier layer views, including partial overlaps.
            const auto a=reinterpret_cast<uintptr_t>(w->data);
            const auto disjoint=[&](const ggml_tensor * prior) {
                if (!prior) return;
                const auto b=reinterpret_cast<uintptr_t>(prior->data);
                if (a>=b ? a-b<ggml_nbytes(prior) : b-a<range->bytes)
                    throw std::invalid_argument("overlapping mapped experts");
            };
            for (const auto & other : banks_) for (auto * prior : other) disjoint(prior);
            for (size_t k=0;k<j;++k) disjoint(bank[k]);
        }
        banks_[layer]=bank;
    }

    const CompactWeights::Layers & banks() const { return banks_; }
};
// Keep the mapped store and all four backends alive. Own the dispatch
// object so its compact banks and the original views cannot be rebound.
class MappedProjection {
    CompactWeights::Layers banks_;
    std::array<std::shared_ptr<CompactWorkspace>,2> host_;
    std::array<CompactLanes::Graphs,2> cache_{};
    std::unique_ptr<CompactLanes> lanes_;
public:
    MappedProjection(const MappedExperts & mapped,const std::array<ggml_backend_t,2> & compact,
                     const std::array<ggml_backend_t,2> & cpu,int64_t count,const std::vector<char> & mask,
                     int64_t cuda_layer,ExpertPartition::Budget budget,
                     std::vector<ExpertPartition::Candidate> ranking,bool overlap=false)
        : banks_(mapped.banks()),lanes_(CompactLanes::load(compact,banks_,count,mask,cuda_layer,budget,std::move(ranking),overlap)) {
        if (!lanes_ || !lanes_->weights || cpu[0]==cpu[1])
            throw std::invalid_argument("invalid mapped projection lanes");
        for (auto * backend : cpu) {
            if (!backend || !ggml_backend_is_cpu(backend))
                throw std::invalid_argument("expected mapped CPU backend");
            for (const auto & w : lanes_->workspaces)
                if (!w || w->backend()==backend) throw std::invalid_argument("shared dispatch backend");
        }
        // All verified Q4 banks have identical dimensions and tensor types.
        for (const auto & bank : banks_) if (bank[0]) {
            const size_t peak=CompactProjection::required(cpu[0],bank);
            for (size_t i=0;i<2;++i) host_[i]=std::make_shared<CompactWorkspace>(cpu[i],peak);
            return;
        }
        throw std::invalid_argument("empty mapped expert set");
    }

    const CompactWeights & weights() const { return *lanes_->weights; }
    int64_t bytes() const { return lanes_->plan.bytes(); }
    std::vector<float> run(size_t lane,int layer,const std::array<int32_t,8> & ids,
                           const std::vector<float> & input) {
        std::vector<float> out(2048*ExpertPartition::slots);
        run_into(lane,layer,ids,input,out);
        return out;
    }

    void run_into(size_t lane,int layer,const std::array<int32_t,8> & ids,
                  const std::vector<float> & input,std::vector<float> & out) {
        if (!banks_.at(layer)[0]) throw std::invalid_argument("unbound mapped layer");
        lanes_->run_into(lane,layer,ids,input,out,[&](int l,const auto & group,const auto & x,auto & dest){
            CompactLanes::project(cache_[lane],host_[lane],banks_[l],l,group,x,dest);
        });
    }
};
} // namespace said_placement
