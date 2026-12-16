// Copyright 2026 tobi-hq Contributors
// SPDX-License-Identifier: Apache-2.0
//
// Zero-dependency RFC 8259 compliant UTF-8 JSON value, parser, and serializer.

#pragma once

#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include <limits>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <variant>
#include <vector>

namespace tobi::json {

class ParseError : public std::runtime_error {
public:
    explicit ParseError(const std::string& msg, size_t offset = 0)
        : std::runtime_error(msg), offset_(offset) {}
    size_t offset() const noexcept { return offset_; }

private:
    size_t offset_;
};

class Value {
public:
    using Null = std::monostate;
    using Array = std::vector<Value>;
    using Object = std::map<std::string, Value>;
    using Storage = std::variant<Null, bool, int64_t, double, std::string, Array, Object>;

    enum class Kind { Null, Bool, Int, Double, String, Array, Object };

    Value() : data_(Null{}) {}
    Value(std::nullptr_t) : data_(Null{}) {}
    Value(bool b) : data_(b) {}
    Value(int i) : data_(static_cast<int64_t>(i)) {}
    Value(int64_t i) : data_(i) {}
    Value(uint64_t u)
        : data_(u <= static_cast<uint64_t>(std::numeric_limits<int64_t>::max())
                    ? Storage(static_cast<int64_t>(u))
                    : Storage(static_cast<double>(u))) {}
    Value(double d) : data_(d) {}
    Value(const char* s) : data_(s ? std::string(s) : std::string()) {}
    Value(std::string s) : data_(std::move(s)) {}
    Value(std::string_view s) : data_(std::string(s)) {}
    Value(Array arr) : data_(std::move(arr)) {}
    Value(Object obj) : data_(std::move(obj)) {}

    static Value array(std::initializer_list<Value> items = {}) {
        return Value(Array(items));
    }

    static Value object(std::initializer_list<std::pair<const std::string, Value>> items = {}) {
        return Value(Object(items));
    }

    Kind kind() const noexcept {
        return static_cast<Kind>(data_.index());
    }

    bool is_null() const noexcept { return std::holds_alternative<Null>(data_); }
    bool is_bool() const noexcept { return std::holds_alternative<bool>(data_); }
    bool is_int() const noexcept { return std::holds_alternative<int64_t>(data_); }
    bool is_double() const noexcept { return std::holds_alternative<double>(data_); }
    bool is_number() const noexcept { return is_int() || is_double(); }
    bool is_string() const noexcept { return std::holds_alternative<std::string>(data_); }
    bool is_array() const noexcept { return std::holds_alternative<Array>(data_); }
    bool is_object() const noexcept { return std::holds_alternative<Object>(data_); }

    bool as_bool(bool def = false) const noexcept {
        if (auto* p = std::get_if<bool>(&data_)) return *p;
        return def;
    }

    int64_t as_int(int64_t def = 0) const noexcept {
        if (auto* p = std::get_if<int64_t>(&data_)) return *p;
        if (auto* p = std::get_if<double>(&data_)) {
            if (std::isfinite(*p) && *p >= static_cast<double>(std::numeric_limits<int64_t>::min()) &&
                *p <= static_cast<double>(std::numeric_limits<int64_t>::max())) {
                return static_cast<int64_t>(*p);
            }
        }
        return def;
    }

    double as_double(double def = 0.0) const noexcept {
        if (auto* p = std::get_if<double>(&data_)) return *p;
        if (auto* p = std::get_if<int64_t>(&data_)) return static_cast<double>(*p);
        return def;
    }

    const std::string& as_string() const {
        static const std::string kEmpty;
        if (auto* p = std::get_if<std::string>(&data_)) return *p;
        return kEmpty;
    }

    std::string as_string(std::string_view def) const {
        if (auto* p = std::get_if<std::string>(&data_)) return *p;
        return std::string(def);
    }

    const Array& as_array() const noexcept {
        static const Array kEmpty;
        if (auto* p = std::get_if<Array>(&data_)) return *p;
        return kEmpty;
    }

    Array& as_array_mut() {
        if (!is_array()) data_ = Array{};
        return std::get<Array>(data_);
    }

    const Object& as_object() const noexcept {
        static const Object kEmpty;
        if (auto* p = std::get_if<Object>(&data_)) return *p;
        return kEmpty;
    }

    Object& as_object_mut() {
        if (!is_object()) data_ = Object{};
        return std::get<Object>(data_);
    }

    bool contains(std::string_view key) const noexcept {
        if (auto* p = std::get_if<Object>(&data_)) {
            return p->find(std::string(key)) != p->end();
        }
        return false;
    }

    const Value* get(std::string_view key) const noexcept {
        if (auto* p = std::get_if<Object>(&data_)) {
            auto it = p->find(std::string(key));
            if (it != p->end()) return &it->second;
        }
        return nullptr;
    }

    Value& operator[](const std::string& key) {
        return as_object_mut()[key];
    }

    const Value& at_or(std::string_view key, const Value& fallback) const noexcept {
        if (const Value* v = get(key)) return *v;
        return fallback;
    }

    std::string get_string(std::string_view key, std::string_view def = "") const {
        if (const Value* v = get(key)) {
            if (v->is_string()) return v->as_string();
        }
        return std::string(def);
    }

    int64_t get_int(std::string_view key, int64_t def = 0) const noexcept {
        if (const Value* v = get(key)) {
            if (v->is_number()) return v->as_int(def);
        }
        return def;
    }

    double get_double(std::string_view key, double def = 0.0) const noexcept {
        if (const Value* v = get(key)) {
            if (v->is_number()) return v->as_double(def);
        }
        return def;
    }

    bool get_bool(std::string_view key, bool def = false) const noexcept {
        if (const Value* v = get(key)) {
            if (v->is_bool()) return v->as_bool(def);
        }
        return def;
    }

    void push_back(Value v) { as_array_mut().push_back(std::move(v)); }

    std::string dump(int indent = -1) const {
        std::string out;
        out.reserve(128);
        dump_into(out, indent, 0);
        return out;
    }

private:
    Storage data_;

    static void dump_string(std::string_view s, std::string& out) {
        out.push_back('"');
        for (unsigned char c : s) {
            switch (c) {
                case '"': out += "\\\""; break;
                case '\\': out += "\\\\"; break;
                case '\b': out += "\\b"; break;
                case '\f': out += "\\f"; break;
                case '\n': out += "\\n"; break;
                case '\r': out += "\\r"; break;
                case '\t': out += "\\t"; break;
                default:
                    if (c < 0x20) {
                        char buf[7];
                        std::snprintf(buf, sizeof(buf), "\\u%04x", static_cast<unsigned int>(c));
                        out += buf;
                    } else {
                        out.push_back(static_cast<char>(c));
                    }
                    break;
            }
        }
        out.push_back('"');
    }

    void dump_into(std::string& out, int indent, int depth) const {
        switch (kind()) {
            case Kind::Null:
                out += "null";
                break;
            case Kind::Bool:
                out += std::get<bool>(data_) ? "true" : "false";
                break;
            case Kind::Int:
                out += std::to_string(std::get<int64_t>(data_));
                break;
            case Kind::Double: {
                double d = std::get<double>(data_);
                if (!std::isfinite(d)) {
                    out += "null";
                } else {
                    char buf[64];
                    std::snprintf(buf, sizeof(buf), "%.17g", d);
                    out += buf;
                }
                break;
            }
            case Kind::String:
                dump_string(std::get<std::string>(data_), out);
                break;
            case Kind::Array: {
                const auto& arr = std::get<Array>(data_);
                if (arr.empty()) {
                    out += "[]";
                    break;
                }
                out.push_back('[');
                for (size_t i = 0; i < arr.size(); ++i) {
                    if (i > 0) out.push_back(',');
                    if (indent >= 0) {
                        out.push_back('\n');
                        out.append(static_cast<size_t>((depth + 1) * indent), ' ');
                    }
                    arr[i].dump_into(out, indent, depth + 1);
                }
                if (indent >= 0) {
                    out.push_back('\n');
                    out.append(static_cast<size_t>(depth * indent), ' ');
                }
                out.push_back(']');
                break;
            }
            case Kind::Object: {
                const auto& obj = std::get<Object>(data_);
                if (obj.empty()) {
                    out += "{}";
                    break;
                }
                out.push_back('{');
                bool first = true;
                for (const auto& [k, v] : obj) {
                    if (!first) out.push_back(',');
                    first = false;
                    if (indent >= 0) {
                        out.push_back('\n');
                        out.append(static_cast<size_t>((depth + 1) * indent), ' ');
                    }
                    dump_string(k, out);
                    out.push_back(':');
                    if (indent >= 0) out.push_back(' ');
                    v.dump_into(out, indent, depth + 1);
                }
                if (indent >= 0) {
                    out.push_back('\n');
                    out.append(static_cast<size_t>(depth * indent), ' ');
                }
                out.push_back('}');
                break;
            }
        }
    }
};

namespace detail {

class Parser {
public:
    explicit Parser(std::string_view input) : src_(input), pos_(0) {}

    Value parse_root() {
        skip_ws();
        Value v = parse_value(0);
        skip_ws();
        if (pos_ != src_.size()) {
            throw ParseError("Trailing characters after JSON value", pos_);
        }
        return v;
    }

private:
    static constexpr int kMaxDepth = 512;
    std::string_view src_;
    size_t pos_;

    void skip_ws() noexcept {
        while (pos_ < src_.size()) {
            char c = src_[pos_];
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
                ++pos_;
            } else {
                break;
            }
        }
    }

    char peek() const {
        if (pos_ >= src_.size()) {
            throw ParseError("Unexpected end of JSON input", pos_);
        }
        return src_[pos_];
    }

    char get() {
        char c = peek();
        ++pos_;
        return c;
    }

    void expect(std::string_view lit) {
        if (src_.substr(pos_, lit.size()) != lit) {
            throw ParseError("Invalid JSON literal", pos_);
        }
        pos_ += lit.size();
    }

    static void append_utf8(uint32_t cp, std::string& out) {
        if (cp <= 0x7F) {
            out.push_back(static_cast<char>(cp));
        } else if (cp <= 0x7FF) {
            out.push_back(static_cast<char>(0xC0 | ((cp >> 6) & 0x1F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else if (cp <= 0xFFFF) {
            out.push_back(static_cast<char>(0xE0 | ((cp >> 12) & 0x0F)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else if (cp <= 0x10FFFF) {
            out.push_back(static_cast<char>(0xF0 | ((cp >> 18) & 0x07)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else {
            throw ParseError("Invalid Unicode code point", 0);
        }
    }

    uint16_t parse_hex4() {
        if (pos_ + 4 > src_.size()) {
            throw ParseError("Incomplete \\uXXXX escape", pos_);
        }
        uint16_t val = 0;
        for (int i = 0; i < 4; ++i) {
            char c = src_[pos_++];
            val <<= 4;
            if (c >= '0' && c <= '9') {
                val |= static_cast<uint16_t>(c - '0');
            } else if (c >= 'a' && c <= 'f') {
                val |= static_cast<uint16_t>(c - 'a' + 10);
            } else if (c >= 'A' && c <= 'F') {
                val |= static_cast<uint16_t>(c - 'A' + 10);
            } else {
                throw ParseError("Invalid hex digit in \\uXXXX escape", pos_ - 1);
            }
        }
        return val;
    }

    std::string parse_string() {
        if (get() != '"') {
            throw ParseError("Expected '\"' at start of string", pos_ - 1);
        }
        std::string out;
        while (pos_ < src_.size()) {
            unsigned char c = static_cast<unsigned char>(src_[pos_++]);
            if (c == '"') {
                return out;
            }
            if (c < 0x20) {
                throw ParseError("Unescaped control character in JSON string", pos_ - 1);
            }
            if (c == '\\') {
                char esc = get();
                switch (esc) {
                    case '"': out.push_back('"'); break;
                    case '\\': out.push_back('\\'); break;
                    case '/': out.push_back('/'); break;
                    case 'b': out.push_back('\b'); break;
                    case 'f': out.push_back('\f'); break;
                    case 'n': out.push_back('\n'); break;
                    case 'r': out.push_back('\r'); break;
                    case 't': out.push_back('\t'); break;
                    case 'u': {
                        uint16_t u1 = parse_hex4();
                        uint32_t cp = u1;
                        if (u1 >= 0xD800 && u1 <= 0xDBFF) {
                            if (pos_ + 2 <= src_.size() && src_[pos_] == '\\' && src_[pos_ + 1] == 'u') {
                                pos_ += 2;
                                uint16_t u2 = parse_hex4();
                                if (u2 < 0xDC00 || u2 > 0xDFFF) {
                                    throw ParseError("Invalid low surrogate in JSON string", pos_ - 4);
                                }
                                cp = 0x10000u + (((static_cast<uint32_t>(u1) - 0xD800u) << 10) |
                                                 (static_cast<uint32_t>(u2) - 0xDC00u));
                            } else {
                                throw ParseError("Unpaired high surrogate in JSON string", pos_);
                            }
                        } else if (u1 >= 0xDC00 && u1 <= 0xDFFF) {
                            throw ParseError("Unpaired low surrogate in JSON string", pos_ - 4);
                        }
                        append_utf8(cp, out);
                        break;
                    }
                    default:
                        throw ParseError("Invalid escape sequence in JSON string", pos_ - 1);
                }
            } else {
                out.push_back(static_cast<char>(c));
            }
        }
        throw ParseError("Unterminated JSON string", pos_);
    }

    Value parse_number() {
        size_t start = pos_;
        if (src_[pos_] == '-') ++pos_;
        if (pos_ >= src_.size()) throw ParseError("Invalid JSON number", start);

        if (src_[pos_] == '0') {
            ++pos_;
            if (pos_ < src_.size() && std::isdigit(static_cast<unsigned char>(src_[pos_]))) {
                throw ParseError("Leading zero in JSON number", pos_);
            }
        } else if (std::isdigit(static_cast<unsigned char>(src_[pos_]))) {
            while (pos_ < src_.size() && std::isdigit(static_cast<unsigned char>(src_[pos_]))) {
                ++pos_;
            }
        } else {
            throw ParseError("Invalid JSON number", pos_);
        }

        bool is_float = false;
        if (pos_ < src_.size() && src_[pos_] == '.') {
            is_float = true;
            ++pos_;
            if (pos_ >= src_.size() || !std::isdigit(static_cast<unsigned char>(src_[pos_]))) {
                throw ParseError("Invalid fraction in JSON number", pos_);
            }
            while (pos_ < src_.size() && std::isdigit(static_cast<unsigned char>(src_[pos_]))) {
                ++pos_;
            }
        }
        if (pos_ < src_.size() && (src_[pos_] == 'e' || src_[pos_] == 'E')) {
            is_float = true;
            ++pos_;
            if (pos_ < src_.size() && (src_[pos_] == '+' || src_[pos_] == '-')) ++pos_;
            if (pos_ >= src_.size() || !std::isdigit(static_cast<unsigned char>(src_[pos_]))) {
                throw ParseError("Invalid exponent in JSON number", pos_);
            }
            while (pos_ < src_.size() && std::isdigit(static_cast<unsigned char>(src_[pos_]))) {
                ++pos_;
            }
        }

        std::string num_str(src_.substr(start, pos_ - start));
        if (!is_float) {
            errno = 0;
            char* endp = nullptr;
            long long val = std::strtoll(num_str.c_str(), &endp, 10);
            if (errno == 0 && endp == num_str.c_str() + num_str.size()) {
                return Value(static_cast<int64_t>(val));
            }
        }
        errno = 0;
        char* endp = nullptr;
        double d = std::strtod(num_str.c_str(), &endp);
        if (errno == ERANGE && !std::isfinite(d)) {
            throw ParseError("Number out of range", start);
        }
        return Value(d);
    }

    Value parse_value(int depth) {
        if (depth > kMaxDepth) {
            throw ParseError("Maximum JSON nesting depth exceeded", pos_);
        }
        skip_ws();
        char c = peek();
        switch (c) {
            case 'n':
                expect("null");
                return Value(nullptr);
            case 't':
                expect("true");
                return Value(true);
            case 'f':
                expect("false");
                return Value(false);
            case '"':
                return Value(parse_string());
            case '[': {
                ++pos_;
                skip_ws();
                Value::Array arr;
                if (peek() == ']') {
                    ++pos_;
                    return Value(std::move(arr));
                }
                while (true) {
                    arr.push_back(parse_value(depth + 1));
                    skip_ws();
                    char sep = get();
                    if (sep == ']') break;
                    if (sep != ',') {
                        throw ParseError("Expected ',' or ']' in array", pos_ - 1);
                    }
                }
                return Value(std::move(arr));
            }
            case '{': {
                ++pos_;
                skip_ws();
                Value::Object obj;
                if (peek() == '}') {
                    ++pos_;
                    return Value(std::move(obj));
                }
                while (true) {
                    skip_ws();
                    std::string key = parse_string();
                    skip_ws();
                    if (get() != ':') {
                        throw ParseError("Expected ':' after object key", pos_ - 1);
                    }
                    Value val = parse_value(depth + 1);
                    obj.insert_or_assign(std::move(key), std::move(val));
                    skip_ws();
                    char sep = get();
                    if (sep == '}') break;
                    if (sep != ',') {
                        throw ParseError("Expected ',' or '}' in object", pos_ - 1);
                    }
                }
                return Value(std::move(obj));
            }
            default:
                if (c == '-' || std::isdigit(static_cast<unsigned char>(c))) {
                    return parse_number();
                }
                throw ParseError("Unexpected character in JSON", pos_);
        }
    }
};

}  // namespace detail

inline Value parse(std::string_view input) {
    return detail::Parser(input).parse_root();
}

}  // namespace tobi::json
