using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

// Strict JSON for share packages and the local library. Objects keep insertion order.
// Rejects duplicate keys, non-finite numbers, malformed UTF-16 escapes and excessive depth.
public static class JsonText {
    public const int MaxDepth = 16;
    public static object Parse(string text) {
        if (text == null) throw new FormatException("JSON 内容为空");
        return new Reader(text).ReadDocument();
    }
    public static string Serialize(object value) {
        var b = new StringBuilder();
        Write(b, value, false, 0);
        return b.ToString();
    }
    public static string Pretty(object value) {
        var b = new StringBuilder();
        Write(b, value, true, 0);
        return b.ToString();
    }
    public static string Canonical(object value) {
        var b = new StringBuilder();
        Write(b, value, false, 0, true);
        return b.ToString();
    }
    public static string AsString(object o) { return o as string; }
    public static bool IsInteger(object o) {
        if (!(o is double)) return false;
        var d = (double)o;
        return !double.IsNaN(d) && !double.IsInfinity(d) && d == Math.Floor(d) && d >= int.MinValue && d <= int.MaxValue;
    }

    sealed class Reader {
        readonly string s; int p;
        public Reader(string text) { s = text; if (s.Length > 0 && s[0] == '\uFEFF') p = 1; }
        public object ReadDocument() {
            Skip(); object v = ReadValue(1); Skip();
            if (p != s.Length) Fail("JSON 末尾存在多余内容");
            return v;
        }
        void Fail(string m) { throw new FormatException(m + "（字符位置 " + p + "）"); }
        void Skip() { while (p < s.Length && (s[p] == ' ' || s[p] == '\t' || s[p] == '\r' || s[p] == '\n')) p++; }
        void Expect(char c) { if (p >= s.Length || s[p] != c) Fail("需要 '" + c + "'"); p++; }
        object ReadValue(int d) {
            if (d > MaxDepth) Fail("JSON 深度超过 " + MaxDepth);
            Skip(); if (p >= s.Length) Fail("内容不完整");
            char c = s[p];
            if (c == '{') return ReadObject(d);
            if (c == '[') return ReadArray(d);
            if (c == '"') return ReadString();
            if (c == 't') { Literal("true"); return true; }
            if (c == 'f') { Literal("false"); return false; }
            if (c == 'n') { Literal("null"); return null; }
            if (c == '-' || (c >= '0' && c <= '9')) return ReadNumber();
            Fail("不支持的值");
            return null;
        }
        void Literal(string word) {
            if (p + word.Length > s.Length || string.CompareOrdinal(s, p, word, 0, word.Length) != 0) Fail("无效字面量");
            p += word.Length;
        }
        Dictionary<string, object> ReadObject(int d) {
            var result = new Dictionary<string, object>(StringComparer.Ordinal);
            Expect('{'); Skip();
            if (p < s.Length && s[p] == '}') { p++; return result; }
            while (true) {
                Skip(); if (p >= s.Length || s[p] != '"') Fail("对象键必须是字符串");
                int keyStart = p; string key = ReadString();
                if (result.ContainsKey(key)) { p = keyStart; Fail("对象包含重复键 '" + key + "'"); }
                Skip(); Expect(':'); object v = ReadValue(d + 1); result.Add(key, v); Skip();
                if (p >= s.Length) Fail("对象未结束");
                if (s[p] == '}') { p++; return result; }
                Expect(','); Skip();
                if (p < s.Length && s[p] == '}') Fail("对象末尾不允许逗号");
            }
        }
        List<object> ReadArray(int d) {
            var result = new List<object>();
            Expect('['); Skip();
            if (p < s.Length && s[p] == ']') { p++; return result; }
            while (true) {
                result.Add(ReadValue(d + 1)); Skip(); if (p >= s.Length) Fail("数组未结束");
                if (s[p] == ']') { p++; return result; }
                Expect(','); Skip();
                if (p < s.Length && s[p] == ']') Fail("数组末尾不允许逗号");
            }
        }
        string ReadString() {
            Expect('"'); var b = new StringBuilder();
            while (p < s.Length) {
                char c = s[p++];
                if (c == '"') return b.ToString();
                if (c < 0x20) Fail("字符串包含未转义控制字符");
                if (c != '\\') { b.Append(c); continue; }
                if (p >= s.Length) Fail("转义序列不完整");
                char e = s[p++];
                switch (e) {
                    case '"': b.Append('"'); break;
                    case '\\': b.Append('\\'); break;
                    case '/': b.Append('/'); break;
                    case 'b': b.Append('\b'); break;
                    case 'f': b.Append('\f'); break;
                    case 'n': b.Append('\n'); break;
                    case 'r': b.Append('\r'); break;
                    case 't': b.Append('\t'); break;
                    case 'u':
                        int high = Hex4();
                        if (high >= 0xD800 && high <= 0xDBFF) {
                            if (p + 1 >= s.Length || s[p] != '\\' || s[p + 1] != 'u') Fail("高位代理缺少低位代理");
                            p += 2; int low = Hex4();
                            if (low < 0xDC00 || low > 0xDFFF) Fail("低位代理无效");
                            b.Append((char)high); b.Append((char)low);
                        } else if (high >= 0xDC00 && high <= 0xDFFF) Fail("孤立低位代理");
                        else b.Append((char)high);
                        break;
                    default: Fail("未知转义字符"); break;
                }
            }
            Fail("字符串未结束"); return null;
        }
        int Hex4() {
            if (p + 4 > s.Length) Fail("Unicode 转义不完整");
            int n = 0;
            for (int i = 0; i < 4; i++) {
                char c = s[p++]; int h;
                if (c >= '0' && c <= '9') h = c - '0';
                else if (c >= 'a' && c <= 'f') h = c - 'a' + 10;
                else if (c >= 'A' && c <= 'F') h = c - 'A' + 10;
                else { Fail("Unicode 转义不是十六进制"); return 0; }
                n = (n << 4) | h;
            }
            return n;
        }
        object ReadNumber() {
            int start = p;
            if (s[p] == '-') p++;
            if (p >= s.Length) Fail("数字不完整");
            if (s[p] == '0') p++;
            else if (s[p] >= '1' && s[p] <= '9') { while (p < s.Length && s[p] >= '0' && s[p] <= '9') p++; }
            else Fail("数字格式无效");
            if (p < s.Length && s[p] == '.') {
                p++; if (p >= s.Length || s[p] < '0' || s[p] > '9') Fail("小数部分缺失");
                while (p < s.Length && s[p] >= '0' && s[p] <= '9') p++;
            }
            if (p < s.Length && (s[p] == 'e' || s[p] == 'E')) {
                p++; if (p < s.Length && (s[p] == '+' || s[p] == '-')) p++;
                if (p >= s.Length || s[p] < '0' || s[p] > '9') Fail("指数部分缺失");
                while (p < s.Length && s[p] >= '0' && s[p] <= '9') p++;
            }
            string token = s.Substring(start, p - start); double d;
            if (!double.TryParse(token, NumberStyles.Float, CultureInfo.InvariantCulture, out d) || double.IsNaN(d) || double.IsInfinity(d))
                Fail("数字超出范围");
            return d;
        }
    }

    static void Esc(StringBuilder b, string s) {
        b.Append('"');
        for (int i = 0; i < s.Length; i++) {
            char c = s[i];
            if (c == '"') b.Append("\\\""); else if (c == '\\') b.Append("\\\\");
            else if (c == '\b') b.Append("\\b"); else if (c == '\f') b.Append("\\f");
            else if (c == '\n') b.Append("\\n"); else if (c == '\r') b.Append("\\r"); else if (c == '\t') b.Append("\\t");
            else if (c < 0x20) b.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
            else if (char.IsHighSurrogate(c) && i + 1 < s.Length && char.IsLowSurrogate(s[i + 1])) { b.Append(c); b.Append(s[++i]); }
            else if (char.IsSurrogate(c)) throw new FormatException("字符串包含孤立代理字符");
            else b.Append(c);
        }
        b.Append('"');
    }
    static void Pad(StringBuilder b, bool pretty, int n) { if (pretty) { b.Append('\n'); b.Append(' ', n * 2); } }
    static void Write(StringBuilder b, object v, bool pretty, int level) { Write(b, v, pretty, level, false); }
    static void Write(StringBuilder b, object v, bool pretty, int level, bool sortKeys) {
        if (v == null) { b.Append("null"); return; }
        if (v is string) { Esc(b, (string)v); return; }
        if (v is bool) { b.Append((bool)v ? "true" : "false"); return; }
        if (v is int || v is long || v is short || v is byte || v is uint) { b.Append(Convert.ToString(v, CultureInfo.InvariantCulture)); return; }
        if (v is double) {
            double d = (double)v; if (double.IsNaN(d) || double.IsInfinity(d)) throw new FormatException("JSON 不支持非有限数字");
            if (d == 0) d = 0; b.Append(d.ToString("R", CultureInfo.InvariantCulture)); return;
        }
        if (v is float) { Write(b, (double)(float)v, pretty, level, sortKeys); return; }
        var dict = v as IDictionary<string, object>;
        if (dict != null) {
            var keys = new List<string>();
            foreach (var kv in dict) keys.Add(kv.Key); if (sortKeys) keys.Sort(StringComparer.Ordinal);
            b.Append('{'); for (int i = 0; i < keys.Count; i++) { if (i > 0) b.Append(','); Pad(b, pretty, level + 1); Esc(b, keys[i]); b.Append(pretty ? ": " : ":"); Write(b, dict[keys[i]], pretty, level + 1, sortKeys); }
            Pad(b, pretty, level); b.Append('}'); return;
        }
        var map = v as IDictionary<string, string>;
        if (map != null) {
            var d = new Dictionary<string, object>(StringComparer.Ordinal); foreach (var kv in map) d[kv.Key] = kv.Value; Write(b, d, pretty, level, sortKeys); return;
        }
        var en = v as IEnumerable;
        if (en != null) {
            var items = new List<object>(); foreach (var x in en) items.Add(x);
            b.Append('['); for (int i = 0; i < items.Count; i++) { if (i > 0) b.Append(','); Pad(b, pretty, level + 1); Write(b, items[i], pretty, level + 1, sortKeys); }
            Pad(b, pretty, level); b.Append(']'); return;
        }
        throw new FormatException("无法序列化类型 " + v.GetType().Name);
    }
}
