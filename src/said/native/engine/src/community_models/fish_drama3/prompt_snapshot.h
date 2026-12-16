#pragma once

#include <cstdint>
#include <stdexcept>
#include <vector>

namespace drama3_cache {

// The prompt key is the only cache-hit marker. Both components overwrite
// their own buffers, so invalidate the old association before either write.
template<class Decoder,class Tower,class Rows>
void save_prompt(Decoder & decoder,Tower & tower,Rows & key,std::vector<float> & saved_hidden,
                 const Rows & prompt,const std::vector<float> & hidden,int64_t width) {
    if (prompt.empty() || decoder.valid_steps()!=static_cast<int64_t>(prompt.size()) ||
        width<=0 || hidden.size()!=static_cast<size_t>(width))
        throw std::runtime_error("Drama 3 inconsistent prompt snapshot");
    // Reserve small metadata first. Never duplicate the large KV snapshots.
    key.reserve(prompt.size());
    saved_hidden.reserve(hidden.size());
    key.clear();
    decoder.save_prompt_state();
    tower.save_prompt_state();
    saved_hidden=hidden;
    key=prompt;
}

template<class Decoder,class Tower,class Restore,class Invalidate>
void restore_pair(Decoder & decoder,Tower & tower,Restore restore,Invalidate invalidate) {
    try { restore(); }
    catch (...) {
        invalidate();
        decoder.reset();
        tower.reset();
        throw;
    }
}

template<class Decoder,class Tower,class Rows>
void restore_prompt(Decoder & decoder,Tower & tower,Rows & key,const std::vector<float> & saved_hidden,
                    int64_t width) {
    restore_pair(decoder,tower,[&]{
        if (key.empty() || width<=0 || saved_hidden.size()!=static_cast<size_t>(width))
            throw std::runtime_error("Drama 3 missing prompt metadata");
        decoder.restore_prompt_state();
        if (decoder.valid_steps()!=static_cast<int64_t>(key.size()))
            throw std::runtime_error("Drama 3 restored prompt length mismatch");
        tower.restore_prompt_state();
    },[&]{key.clear();});
}

// Keep the previous LRU order until both components have been restored.
// A broken entry must not shadow a fresh prefill on the next request.
template<class Decoder,class Tower,class Cache>
void restore_prefix(Decoder & decoder,Tower & tower,Cache & cache,typename Cache::iterator entry) {
    restore_pair(decoder,tower,[&]{
        if (entry->rows.empty() || entry->steps!=static_cast<int64_t>(entry->rows.size()))
            throw std::runtime_error("Drama 3 prefix snapshot length mismatch");
        decoder.import_state(entry->backbone,entry->steps);
        if (decoder.valid_steps()!=entry->steps)
            throw std::runtime_error("Drama 3 imported prefix length mismatch");
        tower.import_state(entry->tower);
    },[&]{cache.erase(entry);});
    cache.splice(cache.begin(),cache,entry);
}

} // namespace drama3_cache
