use std::fs;
use std::hint::black_box;
use std::path::PathBuf;
use std::process::ExitCode;
use std::time::Instant;

fn print_usage() {
    eprintln!("Usage:");
    eprintln!("  opencelst-tools info");
    eprintln!("  opencelst-tools check-font-coverage [--root <DIR>]");
    eprintln!("  opencelst-tools validate-pack <ZIP>...");
    eprintln!("  opencelst-tools sha256 <FILE>...");
    eprintln!("  opencelst-tools captcha-demo [--dark] [--code <4CHAR>] [--out <PNG>]");
    eprintln!("  opencelst-tools bench");
}

fn bench_row<F: FnMut()>(name: &str, iters: u32, mut f: F) {
    // Warmup
    f();
    let t0 = Instant::now();
    for _ in 0..iters {
        f();
    }
    let elapsed = t0.elapsed();
    let us_per_op = elapsed.as_secs_f64() * 1_000_000.0 / iters as f64;
    let ops_per_sec = if us_per_op > 0.0 {
        1_000_000.0 / us_per_op
    } else {
        0.0
    };
    println!("{name:<36} {iters:>6} iters  {us_per_op:>10.2} µs/op  {ops_per_sec:>12.0} ops/s");
}

fn run_bench() {
    println!(
        "=== OpenCELST Pure-Rust Micro-Benchmark (v{}) ===",
        opencelst_core::VERSION
    );
    let risk = opencelst_core::risk::AuthRiskEngine::new(1000);
    let hdrs = vec![
        (
            "User-Agent".to_string(),
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Safari/605".to_string(),
        ),
        ("CF-IPASN".to_string(), "14061".to_string()),
        (
            "X-Forwarded-For".to_string(),
            "1.1.1.1, 8.8.8.8, 9.9.9.9".to_string(),
        ),
    ];
    let params = vec![
        ("bvid".to_string(), "BV1xx411c7mD".to_string()),
        ("cid".to_string(), "123456".to_string()),
        ("qn".to_string(), "64".to_string()),
    ];
    let dirty_err = "HTTP 401 Bearer secret-tok-12345 key=abcdef&token=xyz sk-1234567890 AIzaSy1234567890";
    let raw_json = "<think>planning...</think>```json\n{\"partA\": {\"text\": \"He said \"hello\" loudly.\"}, \"ok\": true}\n```";
    let pcm = vec![0x10u8; 32_000 * 60];

    bench_row("captcha_png_sdf (156x52)", 100, || {
        black_box(
            opencelst_core::captcha::render_graphic_captcha_png("K7M4", false, 156, 52).unwrap(),
        );
    });
    bench_row("risk_engine_evaluate", 2000, || {
        black_box(risk.evaluate(
            "198.51.100.42",
            "h1",
            &hdrs,
            "login",
            "u1",
            "a1",
            100.0,
            &[],
            None,
        ));
    });
    bench_row("wbi_sign_params (MD5)", 5000, || {
        black_box(opencelst_core::signing::sign_wbi_params(
            &params,
            "7cd084941338484aae1ad9425b84077c",
            "4932caff0ff746eab6f01bf08b70ac45",
            1_766_900_000,
        ));
    });
    bench_row("xf_build_signed_url (HMAC-SHA256)", 5000, || {
        black_box(opencelst_core::signing::build_xf_signed_url(
            "ise-api.xfyun.cn",
            "/v2/open-ise",
            "key123",
            "secret456",
            1_766_900_000,
        ));
    });
    bench_row("extract_json_str (think+repair)", 2000, || {
        black_box(opencelst_core::text_ops::extract_json_str(raw_json).unwrap());
    });
    bench_row("sanitize_error_text (secrets)", 5000, || {
        black_box(opencelst_core::text_ops::sanitize_error_text(
            dirty_err,
            &["custom".to_string()],
            300,
            true,
        ));
    });
    bench_row("split_pcm_by_silence (60s)", 200, || {
        black_box(opencelst_core::pcm::split_pcm_by_silence_ranges(&pcm, 42, 55));
    });
    bench_row("mail_classify_http_failure", 10000, || {
        black_box(opencelst_core::mail::classify_http_failure(
            429,
            "daily quota exceeded",
            "",
            120,
            300,
            1800,
            1_766_900_000.0,
        ));
    });
    bench_row("pow_solve_challenge (diff=12)", 5, || {
        black_box(opencelst_core::crypto::solve_challenge("bench-tok", 12));
    });
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() {
        print_usage();
        return ExitCode::from(2);
    }

    match args[0].as_str() {
        "info" => {
            let (os, arch) = opencelst_core::metrics::arch_info();
            let threads = std::thread::available_parallelism()
                .map(|n| n.get())
                .unwrap_or(1);
            println!("opencelst-tools v{}", opencelst_core::VERSION);
            println!("target: {os}/{arch}");
            println!("cpus:   {threads}");
            println!(
                "modules ({}): {}",
                opencelst_core::ENABLED_MODULES.len(),
                opencelst_core::ENABLED_MODULES.join(", ")
            );
            ExitCode::SUCCESS
        }
        "check-font-coverage" => {
            let mut root = PathBuf::from(".");
            let mut i = 1;
            while i < args.len() {
                if args[i] == "--root" && i + 1 < args.len() {
                    root = PathBuf::from(&args[i + 1]);
                    i += 2;
                } else {
                    eprintln!("Unknown argument: {}", args[i]);
                    print_usage();
                    return ExitCode::from(2);
                }
            }
            match opencelst_core::fonts::verify_font_coverage(&root) {
                Ok((total, bmp)) => {
                    println!(
                        "[font coverage OK] Core covers {total} codepoints ({bmp} BMP), 0 missing characters in repo"
                    );
                    ExitCode::SUCCESS
                }
                Err(msg) => {
                    eprintln!("{msg}");
                    ExitCode::from(1)
                }
            }
        }
        "validate-pack" => {
            if args.len() < 2 {
                eprintln!("用法：opencelst-tools validate-pack <题包.zip> [...]");
                return ExitCode::from(2);
            }
            let paths: Vec<PathBuf> = args[1..].iter().map(PathBuf::from).collect();
            let results = opencelst_core::pack::validate_zip_packs_parallel(&paths);
            let mut failed = false;
            for (path, errs) in results {
                if errs.is_empty() {
                    println!("✓ {} 校验通过", path.display());
                } else {
                    failed = true;
                    println!("✗ {}", path.display());
                    for e in errs {
                        println!("  - {e}");
                    }
                }
            }
            if failed {
                ExitCode::from(1)
            } else {
                ExitCode::SUCCESS
            }
        }
        "sha256" => {
            if args.len() < 2 {
                eprintln!("Usage: opencelst-tools sha256 <FILE>...");
                return ExitCode::from(2);
            }
            let mut failed = false;
            for arg in &args[1..] {
                let p = PathBuf::from(arg);
                match opencelst_core::brand::compute_sha256_file_hex(&p) {
                    Ok(digest) => println!("{digest}  {arg}"),
                    Err(e) => {
                        eprintln!("ERROR: {e}");
                        failed = true;
                    }
                }
            }
            if failed {
                ExitCode::from(1)
            } else {
                ExitCode::SUCCESS
            }
        }
        "captcha-demo" => {
            let mut dark = false;
            let mut code: Option<String> = None;
            let mut out: Option<PathBuf> = None;
            let mut i = 1;
            while i < args.len() {
                match args[i].as_str() {
                    "--dark" => {
                        dark = true;
                        i += 1;
                    }
                    "--code" if i + 1 < args.len() => {
                        code = Some(args[i + 1].clone());
                        i += 2;
                    }
                    "--out" if i + 1 < args.len() => {
                        out = Some(PathBuf::from(&args[i + 1]));
                        i += 2;
                    }
                    other => {
                        eprintln!("Unknown argument: {other}");
                        print_usage();
                        return ExitCode::from(2);
                    }
                }
            }
            let text = code.unwrap_or_else(|| opencelst_core::captcha::generate_captcha_code(4));
            let t0 = Instant::now();
            match opencelst_core::captcha::render_graphic_captcha_png(&text, dark, 156, 52) {
                Ok(png) => {
                    let us = t0.elapsed().as_micros();
                    if let Some(path) = out {
                        if let Err(e) = fs::write(&path, &png) {
                            eprintln!("ERROR: write {}: {e}", path.display());
                            return ExitCode::from(1);
                        }
                        println!(
                            "[captcha-demo OK] code={text} dark={dark} bytes={} time={us}µs -> {}",
                            png.len(),
                            path.display()
                        );
                    } else {
                        println!(
                            "[captcha-demo OK] code={text} dark={dark} bytes={} time={us}µs",
                            png.len()
                        );
                    }
                    ExitCode::SUCCESS
                }
                Err(e) => {
                    eprintln!("ERROR: {e}");
                    ExitCode::from(1)
                }
            }
        }
        "bench" => {
            run_bench();
            ExitCode::SUCCESS
        }
        _ => {
            print_usage();
            ExitCode::from(2)
        }
    }
}
