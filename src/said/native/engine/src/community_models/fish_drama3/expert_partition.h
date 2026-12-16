#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <vector>

#include "expert_placement.h"

namespace said_placement {

// Offline Q4_K candidate. A compact bank contains complete, unmodified
// gate/up/down triples. The full host bank remains the fallback.
class ExpertPartition {
public:
    static constexpr int layers = 40, experts = 256, slots = 8;
    static constexpr int64_t slice_bytes = 2048 * 512 / 256 * 144;
    struct Candidate { int layer, expert; int64_t visits; };
    struct Group {
        int count = 0;
        std::array<int32_t,slots> ids{};
        std::array<int,slots> positions{};
    };
    struct Route {
        Group host, compact;
    };
    struct Budget {
        int64_t free_bytes, local_remaining, reserve, alignment;
        // Empty for the weight-only preflight. Unknown scratch (-1) disables
        // placement when planning execution on one or two resident lanes.
        int lanes=0;
        int64_t tensors_per_lane=0, scratch_per_lane=-1;
    };

    ExpertPartition(int64_t count, const std::vector<char> & mask, int64_t cuda_layer,
                    Budget budget, std::vector<Candidate> ranking) {
        validate(layers,count,mask,cuda_layer);
        if (budget.free_bytes<0 || budget.local_remaining<0 || budget.reserve<0 ||
            budget.alignment<=0 || budget.alignment>(1LL<<30) ||
            (budget.alignment & (budget.alignment-1))!=0)
            throw std::invalid_argument("invalid Q4 bank budget");
        const auto room = std::min(budget.free_bytes,budget.local_remaining);
        auto limit = room > budget.reserve ? room-budget.reserve : 0;
        if (budget.lanes<0 || budget.lanes>2 || budget.tensors_per_lane<0 || budget.scratch_per_lane< -1 ||
            (!budget.lanes && (budget.tensors_per_lane || budget.scratch_per_lane!=-1)))
            throw std::invalid_argument("invalid compact lane budget");
        if (budget.lanes) {
            const auto per_lane=limit/budget.lanes;
            if (!budget.tensors_per_lane || budget.scratch_per_lane<0 ||
                budget.tensors_per_lane>per_lane || budget.scratch_per_lane>per_lane-budget.tensors_per_lane) {
                limit=0;
            } else {
                lane_bytes_=(budget.tensors_per_lane+budget.scratch_per_lane)*budget.lanes;
                limit-=lane_bytes_;
            }
        }
        const auto charge = [&](int64_t n) {
            return 3*((slice_bytes*n+budget.alignment-1)/budget.alignment)*budget.alignment;
        };
        for (int i=0;i<layers;++i) {
            allowed_[i]=selected(mask,count,i) && i!=cuda_layer;
            indices_[i].fill(-1);
        }
        for (const auto & c : ranking) {
            require_layer(c.layer);
            if (c.expert<0 || c.expert>=experts || c.visits<=0 || indices_[c.layer][c.expert]!=-1)
                throw std::invalid_argument("invalid or duplicate expert");
            indices_[c.layer][c.expert]=-2;
        }
        std::sort(ranking.begin(),ranking.end(),[](const auto & a,const auto & b) {
            if (a.visits!=b.visits) return a.visits>b.visits;
            return a.layer!=b.layer ? a.layer<b.layer : a.expert<b.expert;
        });
        for (const auto & c : ranking) {
            auto & ids=original_[c.layer];
            const auto delta=charge(ids.size()+1)-charge(ids.size());
            if (delta>limit-used_) continue;
            indices_[c.layer][c.expert]=static_cast<int>(ids.size());
            ids.push_back(c.expert);
            used_+=delta;
        }
    }

    int64_t bytes() const { return used_; }
    int64_t total_bytes() const { return used_ ? used_+lane_bytes_ : 0; }
    bool has_bank(int layer) const {
        return layer>=0 && layer<layers && !original_[layer].empty();
    }
    const std::vector<int> & originals(int layer) const {
        require_layer(layer);
        return original_[layer];
    }

    Route route(int layer, const std::array<int32_t,slots> & ids) const {
        require_layer(layer);
        Route result;
        for (int i=0;i<slots;++i) {
            if (ids[i]<0 || ids[i]>=experts) throw std::invalid_argument("invalid expert route");
            const int local=indices_[layer][ids[i]];
            auto & group=local<0 ? result.host : result.compact;
            group.ids[group.count]=local<0 ? ids[i] : local;
            group.positions[group.count++]=i;
        }
        return result;
    }

    // Restore pre-reduction order, including repeated expert IDs.
    static std::vector<float> restore(const Route & route, const std::vector<float> & host,
                                      const std::vector<float> & compact) {
        std::vector<float> out(slots*2048);
        restore_into(route,host,compact,out);
        return out;
    }

    static void restore_into(const Route & route,const std::vector<float> & host,
                             const std::vector<float> & compact,std::vector<float> & out) {
        constexpr size_t width=2048;
        if (&out==&host || &out==&compact || out.size()!=slots*width)
            throw std::invalid_argument("invalid expert output buffer");
        std::array<const float *,slots> sources{};
        const auto put=[&](const Group & group,const std::vector<float> & src) {
            if (group.count<0 || group.count>slots || src.size()!=width*group.count)
                throw std::invalid_argument("invalid expert result shape");
            for (int i=0;i<group.count;++i) {
                const int slot=group.positions[i];
                if (slot<0 || slot>=slots || sources[slot]) throw std::invalid_argument("invalid expert slot");
                sources[slot]=src.data()+width*i;
            }
        };
        put(route.host,host);
        put(route.compact,compact);
        if (std::find(sources.begin(),sources.end(),nullptr)!=sources.end())
            throw std::invalid_argument("incomplete expert route");
        // Publish only after every source and destination has been validated.
        for (int i=0;i<slots;++i)
            std::memcpy(out.data()+width*i,sources[i],width*sizeof(float));
    }

private:
    void require_layer(int layer) const {
        if (layer<0 || layer>=layers || !allowed_[layer])
            throw std::invalid_argument("not a host Q4 layer");
    }
    std::array<bool,layers> allowed_{};
    std::array<std::array<int,experts>,layers> indices_{};
    std::array<std::vector<int>,layers> original_;
    int64_t used_=0, lane_bytes_=0;
};

} // namespace said_placement
