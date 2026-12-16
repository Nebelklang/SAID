#pragma once

#include "mapped_graph.h"
#include <charconv>
#include <string_view>

namespace said_placement {

// CPU integration trial only. Specify one host layer and an explicit list
// of compact experts, e.g. 16:0,255. Never infer a production ranking.
struct TrialSelection {
    int layer;
    std::vector<ExpertPartition::Candidate> ranking;

    static TrialSelection parse(std::string_view text) {
        const auto number=[](std::string_view token,int limit) {
            int value=-1;
            const auto end=token.data()+token.size();
            const auto r=std::from_chars(token.data(),end,value);
            if (r.ec!=std::errc{} || r.ptr!=end || value<0 || value>=limit || token.front()=='-')
                throw std::invalid_argument("invalid mapped trial index");
            return value;
        };
        const auto colon=text.find(':');
        if (colon==text.npos) throw std::invalid_argument("expected layer:expert list");
        TrialSelection choice{number(text.substr(0,colon),ExpertPartition::layers),{}};
        text.remove_prefix(colon+1);
        std::array<bool,ExpertPartition::experts> seen{};
        for (;;) {
            const auto comma=text.find(',');
            const int id=number(text.substr(0,comma),ExpertPartition::experts);
            if (seen[id] || choice.ranking.size()>=ExpertPartition::slots)
                throw std::invalid_argument("duplicate or excessive trial experts");
            seen[id]=true;
            choice.ranking.push_back({choice.layer,id,1});
            if (comma==text.npos) return choice;
            text.remove_prefix(comma+1);
        }
    }
};

class MappedCpuTrial {
    struct Free { void operator()(ggml_backend_t b) const { ggml_backend_free(b); } };
    std::array<std::unique_ptr<ggml_backend,Free>,4> cpu_;
    std::unique_ptr<MappedProjection> projection_;
public:
    const int layer;
    MappedCpuTrial(const MappedExperts & mapped,const TrialSelection & choice,
                   int64_t count,const std::vector<char> & mask,int64_t cuda_layer,int threads)
        : layer(choice.layer) {
        if (threads<1 || !mapped.banks().at(layer)[0] || layer==cuda_layer || !selected(mask,count,layer))
            throw std::invalid_argument("mapped trial requires a bound host layer and CPU threads");
        for (auto & b : cpu_) {
            b.reset(ggml_backend_cpu_init());
            if (!b) throw std::runtime_error("mapped trial backend unavailable");
            ggml_backend_cpu_set_n_threads(b.get(),threads);
        }
        // Only CPU copies. Limit the bank to the exact requested triples
        // and graph tensors. GGML CPU work memory is managed separately.
        auto * backend=cpu_[0].get();
        const auto peak=CompactProjection::required(backend,mapped.banks()[layer]);
        const int64_t bytes=int64_t(choice.ranking.size())*3*ExpertPartition::slice_bytes;
        const int64_t room=bytes+2*int64_t(peak);
        const std::array<ggml_backend_t,2> compact={backend,cpu_[1].get()},host={cpu_[2].get(),cpu_[3].get()};
        projection_=std::make_unique<MappedProjection>(mapped,compact,host,count,mask,cuda_layer,
            ExpertPartition::Budget{room,room,0,1,2,0,0},choice.ranking,false);
        if (projection_->bytes()!=bytes) throw std::runtime_error("partial mapped trial bank");
    }
    std::unique_ptr<MappedGraph> graph(size_t lane) {
        return std::make_unique<MappedGraph>(*projection_,lane);
    }
};
} // namespace said_placement
