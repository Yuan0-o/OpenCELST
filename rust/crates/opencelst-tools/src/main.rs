use std::path::PathBuf;
use std::process::ExitCode;

fn print_usage() {
    eprintln!("Usage:");
    eprintln!("  opencelst-tools check-font-coverage [--root <DIR>]");
    eprintln!("  opencelst-tools validate-pack <ZIP>...");
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() {
        print_usage();
        return ExitCode::from(2);
    }

    match args[0].as_str() {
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
        _ => {
            print_usage();
            ExitCode::from(2)
        }
    }
}
