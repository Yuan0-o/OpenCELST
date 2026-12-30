use std::borrow::Cow;
use std::collections::{HashMap, HashSet};
use std::fs::File;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};

use rayon::prelude::*;
use serde_json::Value;
use zip::write::SimpleFileOptions;
use zip::{CompressionMethod, ZipArchive, ZipWriter};

fn is_finite_num(v: &Value) -> bool {
    match v {
        Value::Number(n) => n.as_f64().map_or(false, |f| f.is_finite()),
        _ => false,
    }
}

fn as_finite_f64(v: &Value) -> Option<f64> {
    v.as_f64().filter(|f| f.is_finite())
}

fn is_valid_play_count(v: &Value) -> bool {
    match v {
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                i == 1 || i == 2
            } else {
                false
            }
        }
        _ => false,
    }
}

fn value_to_py_str(v: &Value) -> String {
    match v {
        Value::Null => String::new(),
        Value::String(s) => s.clone(),
        Value::Bool(b) => {
            if *b {
                "True".to_string()
            } else {
                "False".to_string()
            }
        }
        other => other.to_string(),
    }
}

fn has_brackets(s: &str) -> bool {
    s.bytes().any(|b| matches!(b, b'(' | b')' | b'[' | b']'))
}

fn referenced_audio(manifest: &serde_json::Map<String, Value>, section: &str) -> Result<Vec<Value>, String> {
    let mut paths: Vec<Value> = Vec::new();
    if section == "full" || section == "part_a" {
        let part_a = manifest
            .get("partA")
            .and_then(Value::as_object)
            .ok_or_else(|| "'partA'".to_string())?;
        let model_audio = part_a.get("modelAudio");
        let video_asset_nonempty = part_a
            .get("videoAsset")
            .map(value_to_py_str)
            .map_or(false, |s| !s.trim().is_empty());
        if let Some(Value::String(s)) = model_audio {
            if !s.trim().is_empty() {
                paths.push(Value::String(s.trim().to_string()));
            } else if !video_asset_nonempty {
                paths.push(Value::String(s.clone()));
            }
        } else if !video_asset_nonempty {
            let val = part_a
                .get("modelAudio")
                .ok_or_else(|| "'modelAudio'".to_string())?;
            paths.push(val.clone());
        }
    }
    if section == "full" || section == "part_b" {
        let part_b = manifest
            .get("partB")
            .and_then(Value::as_object)
            .ok_or_else(|| "'partB'".to_string())?;
        let da = part_b
            .get("dialogueAudio")
            .ok_or_else(|| "'dialogueAudio'".to_string())?;
        paths.push(da.clone());
        let three_qs = part_b
            .get("threeQuestions")
            .and_then(Value::as_array)
            .ok_or_else(|| "'threeQuestions'".to_string())?;
        for q in three_qs {
            let q_obj = q.as_object().ok_or_else(|| "type".to_string())?;
            let r = q_obj
                .get("computerReplyAudio")
                .ok_or_else(|| "'computerReplyAudio'".to_string())?;
            paths.push(r.clone());
        }
        let five_ans = part_b
            .get("fiveAnswers")
            .and_then(Value::as_array)
            .ok_or_else(|| "'fiveAnswers'".to_string())?;
        for q in five_ans {
            let q_obj = q.as_object().ok_or_else(|| "type".to_string())?;
            let qa = q_obj
                .get("questionAudio")
                .ok_or_else(|| "'questionAudio'".to_string())?;
            paths.push(qa.clone());
        }
    }
    if section == "full" || section == "part_c" {
        let part_c = manifest
            .get("partC")
            .and_then(Value::as_object)
            .ok_or_else(|| "'partC'".to_string())?;
        let sa = part_c
            .get("storyAudio")
            .ok_or_else(|| "'storyAudio'".to_string())?;
        paths.push(sa.clone());
    }
    if let Some(Value::Object(prompts)) = manifest.get("prompts") {
        for v in prompts.values() {
            if let Value::String(s) = v {
                let t = s.trim();
                if !t.is_empty() {
                    paths.push(Value::String(t.to_string()));
                }
            }
        }
    }
    Ok(paths)
}

fn sanitize_python_json_nonfinite(input: &str) -> Cow<'_, str> {
    if !input.contains("NaN") && !input.contains("Infinity") {
        return Cow::Borrowed(input);
    }
    let bytes = input.as_bytes();
    let len = bytes.len();
    let mut out = String::with_capacity(len + 16);
    let mut in_string = false;
    let mut escaped = false;
    let mut i = 0;
    while i < len {
        let b = bytes[i];
        if in_string {
            out.push(b as char);
            if escaped {
                escaped = false;
            } else if b == b'\\' {
                escaped = true;
            } else if b == b'"' {
                in_string = false;
            }
            i += 1;
            continue;
        }
        if b == b'"' {
            in_string = true;
            out.push('"');
            i += 1;
            continue;
        }
        let prev_ok = i == 0
            || matches!(
                bytes[i - 1],
                b' ' | b'\t' | b'\r' | b'\n' | b':' | b',' | b'[' | b'{'
            );
        if prev_ok {
            let rest = &bytes[i..];
            let matched = if rest.starts_with(b"-Infinity") {
                Some((b"-Infinity".as_slice(), "\"-Infinity\""))
            } else if rest.starts_with(b"Infinity") {
                Some((b"Infinity".as_slice(), "\"Infinity\""))
            } else if rest.starts_with(b"NaN") {
                Some((b"NaN".as_slice(), "\"NaN\""))
            } else {
                None
            };
            if let Some((tok, replacement)) = matched {
                let end = i + tok.len();
                let next_ok = end == len
                    || matches!(
                        bytes[end],
                        b' ' | b'\t' | b'\r' | b'\n' | b',' | b']' | b'}'
                    );
                if next_ok {
                    out.push_str(replacement);
                    i = end;
                    continue;
                }
            }
        }
        out.push(b as char);
        i += 1;
    }
    Cow::Owned(out)
}

/// Exact 1:1 Rust port of `tools/validate_pack.py::validate`.
pub fn validate_zip_pack(path: &Path) -> Vec<String> {
    let file = match File::open(path) {
        Ok(f) => f,
        Err(e) => return vec![format!("无法打开 zip：{e}")],
    };
    let mut archive = match ZipArchive::new(file) {
        Ok(a) => a,
        Err(e) => return vec![format!("无法打开 zip：{e}")],
    };

    let mut names: HashMap<String, u64> = HashMap::with_capacity(archive.len());
    for i in 0..archive.len() {
        if let Ok(entry) = archive.by_index_raw(i) {
            names.insert(entry.name().to_string(), entry.size());
        }
    }

    if !names.contains_key("manifest.json") {
        return vec!["zip 根目录缺少 manifest.json".to_string()];
    }

    let mut manifest_bytes = Vec::new();
    match archive.by_name("manifest.json") {
        Ok(mut mf) => {
            if let Err(e) = mf.read_to_end(&mut manifest_bytes) {
                return vec![format!("manifest.json 解析失败：{e}")];
            }
        }
        Err(e) => return vec![format!("manifest.json 解析失败：{e}")],
    }

    let manifest_str = match std::str::from_utf8(&manifest_bytes) {
        Ok(s) => s,
        Err(e) => return vec![format!("manifest.json 解析失败：{e}")],
    };
    let sanitized_manifest = sanitize_python_json_nonfinite(manifest_str);
    let manifest_val: Value = match serde_json::from_str(&sanitized_manifest) {
        Ok(v) => v,
        Err(e) => return vec![format!("manifest.json 解析失败：{e}")],
    };
    let manifest = match manifest_val.as_object() {
        Some(obj) => obj,
        None => return vec!["manifest.json 根节点必须为 JSON 对象".to_string()],
    };

    let mut errors: Vec<String> = Vec::new();

    if value_to_py_str(manifest.get("id").unwrap_or(&Value::Null))
        .trim()
        .is_empty()
    {
        errors.push("manifest.json 缺少 id".to_string());
    }
    if value_to_py_str(manifest.get("title").unwrap_or(&Value::Null))
        .trim()
        .is_empty()
    {
        errors.push("manifest.json 缺少 title".to_string());
    }

    if let Some(flow) = manifest.get("flow") {
        if !flow.is_null() {
            match flow.as_object() {
                None => errors.push("manifest.json 的 flow 须为对象".to_string()),
                Some(map) => {
                    for (k, v) in map {
                        let ok = as_finite_f64(v).map_or(false, |f| f >= 0.0);
                        if !ok {
                            errors.push(format!("manifest.json 的 flow.{k} 非法 ({v})"));
                        }
                    }
                }
            }
        }
    }

    if let Some(prompts) = manifest.get("prompts") {
        if !prompts.is_null() {
            match prompts.as_object() {
                None => errors.push("manifest.json 的 prompts 须为对象".to_string()),
                Some(map) => {
                    for (k, v) in map {
                        let ok = v.as_str().map_or(false, |s| !s.trim().is_empty());
                        if !ok {
                            errors.push(format!("manifest.json 的 prompts.{k} 须为非空路径字符串"));
                        }
                    }
                }
            }
        }
    }

    let raw_section = manifest
        .get("section")
        .map(value_to_py_str)
        .unwrap_or_default();
    let trimmed_section = if raw_section.trim().is_empty() {
        "full".to_string()
    } else {
        raw_section.trim().to_ascii_lowercase()
    };
    let section = if matches!(trimmed_section.as_str(), "full" | "part_a" | "part_b" | "part_c") {
        trimmed_section.as_str()
    } else {
        errors.push(format!(
            "manifest.json 的 section 不受支持（仅支持 full/part_a/part_b/part_c）：{:?}",
            manifest.get("section")
        ));
        "full"
    };

    let empty_map = serde_json::Map::new();
    let part_a = match manifest.get("partA").and_then(Value::as_object) {
        Some(o) => o,
        None => {
            if section == "full" || section == "part_a" {
                errors.push("manifest.json 缺少 partA 对象".to_string());
            }
            &empty_map
        }
    };
    let part_b = match manifest.get("partB").and_then(Value::as_object) {
        Some(o) => o,
        None => {
            if section == "full" || section == "part_b" {
                errors.push("manifest.json 缺少 partB 对象".to_string());
            }
            &empty_map
        }
    };
    let part_c = match manifest.get("partC").and_then(Value::as_object) {
        Some(o) => o,
        None => {
            if section == "full" || section == "part_c" {
                errors.push("manifest.json 缺少 partC 对象".to_string());
            }
            &empty_map
        }
    };

    if section == "full" || section == "part_a" {
        match part_a.get("text").and_then(Value::as_str) {
            Some(t) if !t.trim().is_empty() => {
                if has_brackets(t) {
                    errors.push("partA.text 包含括号 ( ) [ ]".to_string());
                }
            }
            _ => errors.push("partA.text 不能为空".to_string()),
        }
    }

    if section == "full" || section == "part_b" {
        match part_b.get("scenarioZh").and_then(Value::as_str) {
            Some(t) if !t.trim().is_empty() => {}
            _ => errors.push("partB.scenarioZh 不能为空".to_string()),
        }
        if let Some(dpc) = part_b.get("dialoguePlayCount") {
            if !dpc.is_null() && !is_valid_play_count(dpc) {
                errors.push(format!("partB.dialoguePlayCount 须为 1 或 2（实际 {dpc}）"));
            }
        }
        match part_b.get("threeQuestions").and_then(Value::as_array) {
            Some(qs) if qs.len() == 3 => {
                for (idx, q) in qs.iter().enumerate() {
                    let num = idx + 1;
                    let q_obj = match q.as_object() {
                        Some(o) => o,
                        None => {
                            errors.push(format!("threeQuestions[{num}] 须为对象"));
                            continue;
                        }
                    };
                    if value_to_py_str(q_obj.get("promptZh").unwrap_or(&Value::Null))
                        .trim()
                        .is_empty()
                    {
                        errors.push(format!("threeQuestions[{num}] 缺少 promptZh"));
                    }
                    if value_to_py_str(q_obj.get("computerReplyTranscript").unwrap_or(&Value::Null))
                        .trim()
                        .is_empty()
                    {
                        errors.push(format!("threeQuestions[{num}] 缺少 computerReplyTranscript"));
                    }
                    if let Some(rpc) = q_obj.get("replyPlayCount") {
                        if !rpc.is_null() && !is_valid_play_count(rpc) {
                            errors.push(format!("threeQuestions[{num}].replyPlayCount 须为 1 或 2"));
                        }
                    }
                    if let Some(rgm) = q_obj.get("replyGapMs") {
                        if !rgm.is_null() {
                            let ok = as_finite_f64(rgm).map_or(false, |f| f >= 0.0);
                            if !ok {
                                errors.push(format!("threeQuestions[{num}].replyGapMs 非法 ({rgm})"));
                            }
                        }
                    }
                }
            }
            Some(qs) => errors.push(format!("threeQuestions 应为 3 题，实际 {} 题", qs.len())),
            None => errors.push("threeQuestions 应为 3 题，实际 0 题".to_string()),
        }
        match part_b.get("fiveAnswers").and_then(Value::as_array) {
            Some(qs) if qs.len() == 5 => {
                for (idx, q) in qs.iter().enumerate() {
                    let num = idx + 1;
                    let q_obj = match q.as_object() {
                        Some(o) => o,
                        None => {
                            errors.push(format!("fiveAnswers[{num}] 须为对象"));
                            continue;
                        }
                    };
                    if value_to_py_str(q_obj.get("questionEn").unwrap_or(&Value::Null))
                        .trim()
                        .is_empty()
                    {
                        errors.push(format!("fiveAnswers[{num}] 缺少 questionEn"));
                    }
                    if let Some(qpc) = q_obj.get("questionPlayCount") {
                        if !qpc.is_null() && !is_valid_play_count(qpc) {
                            errors.push(format!("fiveAnswers[{num}].questionPlayCount 须为 1 或 2"));
                        }
                    }
                    if let Some(qgm) = q_obj.get("questionGapMs") {
                        if !qgm.is_null() {
                            let ok = as_finite_f64(qgm).map_or(false, |f| f >= 0.0);
                            if !ok {
                                errors.push(format!("fiveAnswers[{num}].questionGapMs 非法 ({qgm})"));
                            }
                        }
                    }
                    if let Some(ili) = q_obj.get("includesLeadIn") {
                        if !ili.is_null() && !ili.is_boolean() {
                            errors.push(format!("fiveAnswers[{num}].includesLeadIn 须为布尔值"));
                        }
                    }
                }
            }
            Some(qs) => errors.push(format!("fiveAnswers 应为 5 题，实际 {} 题", qs.len())),
            None => errors.push("fiveAnswers 应为 5 题，实际 0 题".to_string()),
        }
    }

    if section == "full" || section == "part_c" {
        match part_c.get("storyHintZh").and_then(Value::as_str) {
            Some(t) if !t.trim().is_empty() => {}
            _ => errors.push("partC.storyHintZh 不能为空".to_string()),
        }
        match part_c.get("keywords").and_then(Value::as_array) {
            Some(arr) if !arr.is_empty() => {}
            _ => errors.push("partC.keywords 不能为空".to_string()),
        }
        match part_c.get("storyTranscript").and_then(Value::as_str) {
            Some(t) if !t.trim().is_empty() => {
                if has_brackets(t) {
                    errors.push("partC.storyTranscript 包含括号 ( ) [ ]".to_string());
                }
            }
            _ => errors.push("partC.storyTranscript 不能为空".to_string()),
        }
        match part_c.get("keyPoints").and_then(Value::as_array) {
            Some(arr) if !arr.is_empty() => {}
            _ => errors.push("partC.keyPoints 不能为空".to_string()),
        }
    }

    match referenced_audio(manifest, section) {
        Ok(audio_list) => {
            for audio in audio_list {
                match audio.as_str() {
                    Some(s) if !s.trim().is_empty() => match names.get(s) {
                        None => errors.push(format!("缺少音频文件 {s}")),
                        Some(&sz) if sz <= 1024 => {
                            errors.push(format!("音频文件 {s} 过小（{sz} 字节，须 > 1KB）"));
                        }
                        Some(_) => {}
                    },
                    _ => errors.push(format!("音频路径非法：{audio}")),
                }
            }
        }
        Err(e) => errors.push(format!("manifest.json 缺少字段 {e}")),
    }

    if section == "full" || section == "part_a" {
        let video_asset = part_a.get("videoAsset");
        let has_va = video_asset.map_or(false, |v| match v {
            Value::Null => false,
            Value::Bool(b) => *b,
            Value::String(s) => !s.is_empty(),
            _ => true,
        });
        if has_va {
            let va_str = value_to_py_str(video_asset.unwrap());
            match names.get(&va_str) {
                None => errors.push(format!("缺少视频文件 {va_str}")),
                Some(&sz) if sz <= 10240 => {
                    errors.push(format!("视频文件 {va_str} 过小（{sz} 字节，须 > 10KB）"));
                }
                Some(_) => {}
            }
        } else if value_to_py_str(part_a.get("modelAudio").unwrap_or(&Value::Null))
            .trim()
            .is_empty()
        {
            errors.push("partA.modelAudio 与 partA.videoAsset 不能同时为空".to_string());
        }

        if let Some(subtitles) = part_a.get("subtitles") {
            if !subtitles.is_null() {
                match subtitles.as_array() {
                    None => errors.push("partA.subtitles 须为数组".to_string()),
                    Some(arr) => {
                        for (idx, cue) in arr.iter().enumerate() {
                            let num = idx + 1;
                            let obj = match cue.as_object() {
                                Some(o) => o,
                                None => {
                                    errors.push(format!("partA.subtitles[{num}] 须为对象"));
                                    continue;
                                }
                            };
                            let s_ms = obj.get("startMs");
                            let e_ms = obj.get("endMs");
                            let s_f = s_ms.and_then(as_finite_f64);
                            let e_f = e_ms.and_then(as_finite_f64);
                            if s_f.is_none() || e_f.is_none() || s_f.unwrap() < 0.0 || e_f.unwrap() < s_f.unwrap() {
                                let s_disp = s_ms.map(value_to_py_str).unwrap_or_default();
                                let e_disp = e_ms.map(value_to_py_str).unwrap_or_default();
                                errors.push(format!("partA.subtitles[{num}] 时间轴非法 ({s_disp}..{e_disp})"));
                            }
                            if value_to_py_str(obj.get("text").unwrap_or(&Value::Null))
                                .trim()
                                .is_empty()
                            {
                                errors.push(format!("partA.subtitles[{num}] text 为空"));
                            }
                        }
                    }
                }
            }
        }

        if let Some(vt) = part_a.get("videoTimeline") {
            if !vt.is_null() {
                match vt.as_object() {
                    None => errors.push("partA.videoTimeline 须为对象".to_string()),
                    Some(obj) => {
                        for k in ["listenStartSec", "listenEndSec", "recStartSec", "recEndSec"] {
                            let v = obj.get(k).unwrap_or(&Value::Null);
                            let ok = is_finite_num(v) && as_finite_f64(v).unwrap() >= 0.0;
                            if !ok {
                                errors.push(format!("partA.videoTimeline.{k} 非法 ({v})"));
                            }
                        }
                        if let (Some(ls), Some(le)) = (
                            obj.get("listenStartSec").and_then(as_finite_f64),
                            obj.get("listenEndSec").and_then(as_finite_f64),
                        ) {
                            if le <= ls {
                                errors.push("partA.videoTimeline.listenEndSec 须大于 listenStartSec".to_string());
                            }
                        }
                        if let (Some(rs), Some(re)) = (
                            obj.get("recStartSec").and_then(as_finite_f64),
                            obj.get("recEndSec").and_then(as_finite_f64),
                        ) {
                            if re <= rs {
                                errors.push("partA.videoTimeline.recEndSec 须大于 recStartSec".to_string());
                            }
                        }
                    }
                }
            }
        }

        if let Some(vs) = part_a.get("videoSource") {
            if !vs.is_null() {
                match vs.as_object() {
                    None => errors.push("partA.videoSource 须为对象".to_string()),
                    Some(obj) => {
                        if value_to_py_str(obj.get("provider").unwrap_or(&Value::Null))
                            .trim()
                            .is_empty()
                        {
                            errors.push("partA.videoSource 缺少 provider".to_string());
                        }
                        if value_to_py_str(obj.get("mode").unwrap_or(&Value::Null))
                            .trim()
                            .is_empty()
                        {
                            errors.push("partA.videoSource 缺少 mode".to_string());
                        }
                        if let Some(clips) = obj.get("clips") {
                            if !clips.is_null() {
                                match clips.as_array() {
                                    None => errors.push("partA.videoSource.clips 须为数组".to_string()),
                                    Some(arr) => {
                                        for (idx, clip) in arr.iter().enumerate() {
                                            let num = idx + 1;
                                            let cobj = match clip.as_object() {
                                                Some(o) => o,
                                                None => {
                                                    errors.push(format!("partA.videoSource.clips[{num}] 须为对象"));
                                                    continue;
                                                }
                                            };
                                            let u = value_to_py_str(cobj.get("url").unwrap_or(&Value::Null));
                                            let ut = u.trim();
                                            if ut.is_empty()
                                                || !(ut.starts_with("http://") || ut.starts_with("https://"))
                                            {
                                                errors.push(format!(
                                                    "partA.videoSource.clips[{num}] url 非法 ({ut})"
                                                ));
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    errors
}

/// Parallel batch validation across multiple zip packs using rayon.
pub fn validate_zip_packs_parallel(paths: &[PathBuf]) -> Vec<(PathBuf, Vec<String>)> {
    paths
        .par_iter()
        .map(|p| (p.clone(), validate_zip_pack(p)))
        .collect()
}

/// Repack a zip archive using `raw_copy_file` for untouched entries (zero recompression!).
pub fn repack_zip_with_overrides(
    src_zip: &Path,
    dst_zip: &Path,
    skip_names: &HashSet<String>,
    memory_files: &[(String, Vec<u8>)],
    disk_files: &[(String, PathBuf)],
) -> Result<(), String> {
    let in_file = File::open(src_zip).map_err(|e| format!("无法打开源 zip: {e}"))?;
    let mut zin = ZipArchive::new(in_file).map_err(|e| format!("源 zip 无效: {e}"))?;

    let out_file = File::create(dst_zip).map_err(|e| format!("无法创建目标 zip: {e}"))?;
    let mut zout = ZipWriter::new(out_file);

    for i in 0..zin.len() {
        let entry = zin
            .by_index_raw(i)
            .map_err(|e| format!("读取 zip 条目失败: {e}"))?;
        if skip_names.contains(entry.name()) {
            continue;
        }
        zout.raw_copy_file(entry)
            .map_err(|e| format!("复制 zip 条目失败: {e}"))?;
    }

    let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
    for (arcname, data) in memory_files {
        zout.start_file(arcname, opts)
            .map_err(|e| format!("写入 zip 条目 {arcname} 失败: {e}"))?;
        zout.write_all(data)
            .map_err(|e| format!("写入 zip 数据 {arcname} 失败: {e}"))?;
    }
    for (arcname, path) in disk_files {
        let mut f = File::open(path).map_err(|e| format!("打开待打包文件失败: {e}"))?;
        zout.start_file(arcname, opts)
            .map_err(|e| format!("写入 zip 条目 {arcname} 失败: {e}"))?;
        std::io::copy(&mut f, &mut zout)
            .map_err(|e| format!("拷贝文件到 zip 失败: {e}"))?;
    }

    zout.finish().map_err(|e| format!("完成 zip 写入失败: {e}"))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write_minimal_valid_zip(path: &Path) {
        let manifest = serde_json::json!({
            "schemaVersion": 3,
            "id": "test-001",
            "title": "Test Paper",
            "partA": {
                "modelAudio": "media/partA/audio.mp3",
                "text": "Hello world this is a simple reading aloud passage."
            },
            "partB": {
                "scenarioZh": "你是李华",
                "dialogueAudio": "media/partB/dialogue.mp3",
                "threeQuestions": [
                    {"promptZh": "q1", "computerReplyTranscript": "a1", "computerReplyAudio": "media/partB/r1.mp3"},
                    {"promptZh": "q2", "computerReplyTranscript": "a2", "computerReplyAudio": "media/partB/r2.mp3"},
                    {"promptZh": "q3", "computerReplyTranscript": "a3", "computerReplyAudio": "media/partB/r3.mp3"}
                ],
                "fiveAnswers": [
                    {"questionEn": "Q1?", "questionAudio": "media/partB/q1.mp3"},
                    {"questionEn": "Q2?", "questionAudio": "media/partB/q2.mp3"},
                    {"questionEn": "Q3?", "questionAudio": "media/partB/q3.mp3"},
                    {"questionEn": "Q4?", "questionAudio": "media/partB/q4.mp3"},
                    {"questionEn": "Q5?", "questionAudio": "media/partB/q5.mp3"}
                ]
            },
            "partC": {
                "storyHintZh": "故事梗概",
                "keywords": [{"en": "book", "zh": "书"}],
                "storyAudio": "media/partC/story.mp3",
                "storyTranscript": "Tom read a good book yesterday.",
                "keyPoints": ["Tom read a book"]
            }
        });
        let f = File::create(path).unwrap();
        let mut z = ZipWriter::new(f);
        let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
        z.start_file("manifest.json", opts).unwrap();
        z.write_all(serde_json::to_string_pretty(&manifest).unwrap().as_bytes())
            .unwrap();
        let dummy_audio = vec![0x42u8; 2048];
        for name in [
            "media/partA/audio.mp3",
            "media/partB/dialogue.mp3",
            "media/partB/r1.mp3",
            "media/partB/r2.mp3",
            "media/partB/r3.mp3",
            "media/partB/q1.mp3",
            "media/partB/q2.mp3",
            "media/partB/q3.mp3",
            "media/partB/q4.mp3",
            "media/partB/q5.mp3",
            "media/partC/story.mp3",
        ] {
            z.start_file(name, opts).unwrap();
            z.write_all(&dummy_audio).unwrap();
        }
        z.finish().unwrap();
    }

    #[test]
    fn test_validate_and_repack_raw_copy() {
        let dir = std::env::temp_dir().join(format!("oc_pack_test_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let src = dir.join("src.zip");
        let dst = dir.join("dst.zip");
        write_minimal_valid_zip(&src);

        assert!(validate_zip_pack(&src).is_empty());

        let mut skip = HashSet::new();
        skip.insert("manifest.json".to_string());
        let new_manifest = br#"{"schemaVersion":3,"id":"test-001","title":"Updated"}"#.to_vec();
        // Actually reuse valid manifest with updated title
        let mut za = ZipArchive::new(File::open(&src).unwrap()).unwrap();
        let mut m: Value = serde_json::from_reader(za.by_name("manifest.json").unwrap()).unwrap();
        m["title"] = Value::String("Updated Title".to_string());
        let _ = new_manifest;
        repack_zip_with_overrides(
            &src,
            &dst,
            &skip,
            &[("manifest.json".to_string(), serde_json::to_vec_pretty(&m).unwrap())],
            &[],
        )
        .unwrap();

        assert!(validate_zip_pack(&dst).is_empty());
        // Verify untouched MP3 matches bit-for-bit
        let mut z1 = ZipArchive::new(File::open(&src).unwrap()).unwrap();
        let mut z2 = ZipArchive::new(File::open(&dst).unwrap()).unwrap();
        let mut b1 = Vec::new();
        let mut b2 = Vec::new();
        z1.by_name("media/partC/story.mp3").unwrap().read_to_end(&mut b1).unwrap();
        z2.by_name("media/partC/story.mp3").unwrap().read_to_end(&mut b2).unwrap();
        assert_eq!(b1, b2);

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_sanitize_python_json_nonfinite_and_flow_nan() {
        let raw = r#"{"a": NaN, "b": Infinity, "c": -Infinity, "s": "NaN and Infinity"}"#;
        let sanitized = sanitize_python_json_nonfinite(raw);
        assert_eq!(
            sanitized.as_ref(),
            r#"{"a": "NaN", "b": "Infinity", "c": "-Infinity", "s": "NaN and Infinity"}"#
        );
        let parsed: Value = serde_json::from_str(&sanitized).unwrap();
        assert_eq!(parsed["a"], Value::String("NaN".to_string()));
        assert_eq!(parsed["s"], Value::String("NaN and Infinity".to_string()));

        let dir = std::env::temp_dir().join(format!("oc_pack_nan_test_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let src = dir.join("nan.zip");
        let manifest_with_nan = r#"{
            "id": "vid-only",
            "title": "Video Only Part A",
            "flow": {"partAPrepSec": NaN},
            "partA": {"text": "Hello world.", "videoAsset": "media/partA/video.mp4"},
            "partB": {
                "scenarioZh": "场景",
                "dialogueAudio": "media/partB/dialogue.mp3",
                "threeQuestions": [
                    {"promptZh": "问", "computerReplyTranscript": "Yes.", "computerReplyAudio": "media/partB/reply1.mp3"},
                    {"promptZh": "问", "computerReplyTranscript": "Yes.", "computerReplyAudio": "media/partB/reply2.mp3"},
                    {"promptZh": "问", "computerReplyTranscript": "Yes.", "computerReplyAudio": "media/partB/reply3.mp3"}
                ],
                "fiveAnswers": [
                    {"questionEn": "Why?", "questionAudio": "media/partB/question1.mp3"},
                    {"questionEn": "Why?", "questionAudio": "media/partB/question2.mp3"},
                    {"questionEn": "Why?", "questionAudio": "media/partB/question3.mp3"},
                    {"questionEn": "Why?", "questionAudio": "media/partB/question4.mp3"},
                    {"questionEn": "Why?", "questionAudio": "media/partB/question5.mp3"}
                ]
            },
            "partC": {
                "storyHintZh": "梗概",
                "storyAudio": "media/partC/story.mp3",
                "keywords": [{"en": "a", "zh": "甲"}],
                "storyTranscript": "Story.",
                "keyPoints": ["k"]
            }
        }"#;
        let f = File::create(&src).unwrap();
        let mut z = ZipWriter::new(f);
        let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
        z.start_file("manifest.json", opts).unwrap();
        z.write_all(manifest_with_nan.as_bytes()).unwrap();
        for name in [
            "media/partB/dialogue.mp3",
            "media/partB/reply1.mp3",
            "media/partB/reply2.mp3",
            "media/partB/reply3.mp3",
            "media/partB/question1.mp3",
            "media/partB/question2.mp3",
            "media/partB/question3.mp3",
            "media/partB/question4.mp3",
            "media/partB/question5.mp3",
            "media/partC/story.mp3",
        ] {
            z.start_file(name, opts).unwrap();
            z.write_all(&vec![0x42u8; 1025]).unwrap();
        }
        z.start_file("media/partA/video.mp4", opts).unwrap();
        z.write_all(&vec![0x56u8; 10241]).unwrap();
        z.finish().unwrap();

        let errs = validate_zip_pack(&src);
        assert!(
            errs.iter().any(|e| e.contains("flow.partAPrepSec")),
            "expected flow.partAPrepSec error, got: {errs:?}"
        );
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_partb_gap_and_lead_in_validation() {
        let dir = std::env::temp_dir().join(format!("oc_pack_partb_test_{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let src = dir.join("partb.zip");
        let manifest = serde_json::json!({
            "id": "partb-edge",
            "section": "part_b",
            "title": "Part B Edge Validation",
            "partB": {
                "scenarioZh": "场景",
                "dialogueAudio": "media/partB/dialogue.mp3",
                "threeQuestions": [
                    {"promptZh": "问", "computerReplyTranscript": "Yes.", "computerReplyAudio": "media/partB/reply1.mp3", "replyPlayCount": 2, "replyGapMs": -1},
                    {"promptZh": "问", "computerReplyTranscript": "Yes.", "computerReplyAudio": "media/partB/reply2.mp3", "replyPlayCount": 2, "replyGapMs": 5000},
                    {"promptZh": "问", "computerReplyTranscript": "Yes.", "computerReplyAudio": "media/partB/reply3.mp3", "replyPlayCount": 2, "replyGapMs": 5000}
                ],
                "fiveAnswers": [
                    {"questionEn": "Why?", "questionAudio": "media/partB/question1.mp3", "questionPlayCount": 2, "questionGapMs": -5, "includesLeadIn": "no"},
                    {"questionEn": "Why?", "questionAudio": "media/partB/question2.mp3", "questionPlayCount": 2, "questionGapMs": 5000, "includesLeadIn": false},
                    {"questionEn": "Why?", "questionAudio": "media/partB/question3.mp3", "questionPlayCount": 2, "questionGapMs": 5000, "includesLeadIn": false},
                    {"questionEn": "Why?", "questionAudio": "media/partB/question4.mp3", "questionPlayCount": 2, "questionGapMs": 5000, "includesLeadIn": false},
                    {"questionEn": "Why?", "questionAudio": "media/partB/question5.mp3", "questionPlayCount": 2, "questionGapMs": 5000, "includesLeadIn": false}
                ]
            }
        });
        let f = File::create(&src).unwrap();
        let mut z = ZipWriter::new(f);
        let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
        z.start_file("manifest.json", opts).unwrap();
        z.write_all(serde_json::to_string(&manifest).unwrap().as_bytes()).unwrap();
        for name in [
            "media/partB/dialogue.mp3",
            "media/partB/reply1.mp3",
            "media/partB/reply2.mp3",
            "media/partB/reply3.mp3",
            "media/partB/question1.mp3",
            "media/partB/question2.mp3",
            "media/partB/question3.mp3",
            "media/partB/question4.mp3",
            "media/partB/question5.mp3",
        ] {
            z.start_file(name, opts).unwrap();
            z.write_all(&vec![0x42u8; 1025]).unwrap();
        }
        z.finish().unwrap();

        let errs = validate_zip_pack(&src);
        assert!(errs.iter().any(|e| e.contains("threeQuestions[1].replyGapMs")), "got: {errs:?}");
        assert!(errs.iter().any(|e| e.contains("fiveAnswers[1].questionGapMs")), "got: {errs:?}");
        assert!(errs.iter().any(|e| e.contains("fiveAnswers[1].includesLeadIn")), "got: {errs:?}");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
