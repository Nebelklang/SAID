#pragma once

#include <algorithm>
#include <charconv>
#include <cstdint>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace said_placement {

inline void validate(int64_t layers, int64_t count, const std::vector<char> & mask, int64_t cuda_layer) {
    if (layers <= 0 || count < 0 || count > layers || cuda_layer < -1 || cuda_layer >= layers)
        throw std::runtime_error("Drama 3 invalid expert layer budget or CUDA index");
    if (!mask.empty() && (mask.size() != static_cast<size_t>(layers) ||
        std::any_of(mask.begin(), mask.end(), [](char bit) { return bit != 0 && bit != 1; }) ||
        std::count(mask.begin(), mask.end(), 1) != count))
        throw std::runtime_error("Drama 3 CPU expert mask must contain one bit per layer and match the budget");
}

inline std::vector<char> parse(std::string_view value, int64_t layers, int64_t count) {
    validate(layers, count, {}, -1);
    if (value == "first") return {};
    std::vector<char> mask(static_cast<size_t>(layers), 0);
    if (value == "last") {
        std::fill(mask.end() - count, mask.end(), 1);
        return mask;
    }
    const auto index = [layers](std::string_view token) {
        while (!token.empty() && token.front() == ' ') token.remove_prefix(1);
        while (!token.empty() && token.back() == ' ') token.remove_suffix(1);
        if (token.empty() || token.front() == '-') throw std::runtime_error("Missing or negative CPU expert index");
        int64_t n = 0;
        const auto end = token.data() + token.size();
        const auto result = std::from_chars(token.data(), end, n);
        if (result.ec != std::errc{} || result.ptr != end || n >= layers)
            throw std::runtime_error("Invalid CPU expert layer index");
        return n;
    };
    for (;;) {
        const auto comma = value.find(',');
        const auto part = value.substr(0, comma);
        const auto dash = part.find('-');
        const auto from = index(part.substr(0, dash));
        const auto to = dash == part.npos ? from : index(part.substr(dash + 1));
        if (from > to) throw std::runtime_error("Reversed CPU expert layer range");
        std::fill(mask.begin() + from, mask.begin() + to + 1, 1);
        if (comma == value.npos) break;
        value.remove_prefix(comma + 1);
    }
    validate(layers, count, mask, -1);
    return mask;
}

inline bool selected(const std::vector<char> & mask, int64_t count, int64_t layer) {
    return mask.empty() ? layer < count : mask.at(static_cast<size_t>(layer)) != 0;
}

} // namespace said_placement
