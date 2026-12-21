//! Zero-dependency top-level JSON object entry scanner & sorter.
//!
//! Scans a UTF-8 JSON object (`{ "k1": v1, "k2": v2, ... }`) in a single linear pass,
//! optionally sorts and deduplicates (last-wins) by unescaped UTF-8 key order
//! (which equals Python Unicode `str` order!), and writes `(key_start, key_end,
//! entry_start, entry_end)` byte offsets with zero Python heap allocations.
//!
//! Return value:
//!   >= 0 : number of top-level entries written (deduplicated if sorted)
//!   -1   : input is not a JSON object (e.g., array/primitive)
//!   -2   : malformed JSON structure
//!   -3   : output buffer too small (required capacity written to *out_needed)
//!
//! `*out_flags`:
//!   bit 0 (1): output is already sorted & deduplicated by exact Python str key order

use std::slice;

#[inline(always)]
fn is_ws(b: u8) -> bool {
    matches!(b, b' ' | b'\t' | b'\r' | b'\n')
}

#[inline(always)]
fn skip_ws(data: &[u8], mut i: usize) -> usize {
    let n = data.len();
    while i < n && is_ws(data[i]) {
        i += 1;
    }
    i
}

#[inline(always)]
fn skip_string(data: &[u8], start: usize) -> Option<(usize, bool)> {
    let n = data.len();
    let mut i = start + 1;
    let mut escaped = false;
    while i < n {
        let b = data[i];
        if b == b'"' {
            return Some((i + 1, escaped));
        }
        if b == b'\\' {
            escaped = true;
            i += 2;
            if i > n {
                return None;
            }
            continue;
        }
        if b < 0x20 {
            return None;
        }
        i += 1;
    }
    None
}

#[derive(Clone, Copy)]
struct Entry {
    ks: u32,
    ke: u32,
    es: u32,
    ee: u32,
    seq: u32,
}

#[no_mangle]
pub unsafe extern "C" fn scan_json_object_entries(
    ptr: *const u8,
    len: usize,
    out_offsets: *mut u32,
    max_entries: usize,
    out_needed: *mut usize,
    out_flags: *mut u32,
) -> i64 {
    if !out_flags.is_null() {
        *out_flags = 0;
    }
    if ptr.is_null() || len == 0 || len > (u32::MAX as usize) {
        return -2;
    }
    let data = slice::from_raw_parts(ptr, len);
    let mut i = skip_ws(data, 0);
    if i >= len {
        return -2;
    }
    if data[i] != b'{' {
        return -1;
    }
    i = skip_ws(data, i + 1);
    if i >= len {
        return -2;
    }
    if data[i] == b'}' {
        let tail = skip_ws(data, i + 1);
        if tail == len {
            if !out_flags.is_null() {
                *out_flags = 1;
            }
            return 0;
        }
        return -2;
    }

    let mut entries: Vec<Entry> = Vec::with_capacity((len / 64).clamp(64, 262_144));
    let mut any_key_escaped = false;

    loop {
        if i >= len || data[i] != b'"' {
            return -2;
        }
        let entry_start = i;
        let key_start = i;
        let Some((key_end, key_escaped)) = skip_string(data, i) else {
            return -2;
        };
        if key_escaped {
            any_key_escaped = true;
        }
        i = skip_ws(data, key_end);
        if i >= len || data[i] != b':' {
            return -2;
        }
        i = skip_ws(data, i + 1);
        if i >= len {
            return -2;
        }

        let val_start = i;
        let mut depth: usize = 0;
        loop {
            if i >= len {
                return -2;
            }
            match data[i] {
                b'"' => {
                    let Some((next, _)) = skip_string(data, i) else {
                        return -2;
                    };
                    i = next;
                    if depth == 0 {
                        break;
                    }
                }
                b'{' | b'[' => {
                    depth += 1;
                    i += 1;
                }
                b'}' | b']' => {
                    if depth == 0 {
                        break;
                    }
                    depth -= 1;
                    i += 1;
                    if depth == 0 {
                        break;
                    }
                }
                b',' if depth == 0 => {
                    break;
                }
                _ => {
                    i += 1;
                }
            }
        }
        if i == val_start {
            return -2;
        }
        let mut entry_end = i;
        while entry_end > val_start && is_ws(data[entry_end - 1]) {
            entry_end -= 1;
        }
        if entry_end == val_start {
            return -2;
        }

        let seq = entries.len() as u32;
        entries.push(Entry {
            ks: key_start as u32,
            ke: key_end as u32,
            es: entry_start as u32,
            ee: entry_end as u32,
            seq,
        });

        i = skip_ws(data, i);
        if i >= len {
            return -2;
        }
        if data[i] == b',' {
            i = skip_ws(data, i + 1);
            continue;
        }
        if data[i] == b'}' {
            let tail = skip_ws(data, i + 1);
            if tail != len {
                return -2;
            }
            break;
        }
        return -2;
    }

    if !any_key_escaped {
        // UTF-8 byte order == Unicode codepoint order; tie-break by seq so last-wins dedup keeps latest.
        entries.sort_unstable_by(|a, b| {
            let ka = &data[(a.ks as usize + 1)..(a.ke as usize - 1)];
            let kb = &data[(b.ks as usize + 1)..(b.ke as usize - 1)];
            ka.cmp(kb).then(a.seq.cmp(&b.seq))
        });
        // Deduplicate keeping the LAST occurrence of each identical key
        let mut write = 0usize;
        let total = entries.len();
        for read in 0..total {
            let is_last = read + 1 == total || {
                let ka = &data[(entries[read].ks as usize + 1)..(entries[read].ke as usize - 1)];
                let kb = &data[(entries[read + 1].ks as usize + 1)..(entries[read + 1].ke as usize - 1)];
                ka != kb
            };
            if is_last {
                entries[write] = entries[read];
                write += 1;
            }
        }
        entries.truncate(write);
        if !out_flags.is_null() {
            *out_flags = 1;
        }
    }

    let final_count = entries.len();
    if !out_needed.is_null() {
        *out_needed = final_count;
    }
    if out_offsets.is_null() || final_count > max_entries {
        return -3;
    }
    let out = slice::from_raw_parts_mut(out_offsets, final_count * 4);
    for (idx, e) in entries.iter().enumerate() {
        let base = idx * 4;
        out[base] = e.ks;
        out[base + 1] = e.ke;
        out[base + 2] = e.es;
        out[base + 3] = e.ee;
    }
    final_count as i64
}
