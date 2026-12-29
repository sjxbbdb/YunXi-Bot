use std::{env, path::PathBuf, process::Command};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=src/natural.m");
    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("macos") {
        return Ok(());
    }
    println!("cargo:rerun-if-env-changed=MACOSX_DEPLOYMENT_TARGET");
    println!("cargo:rerun-if-env-changed=SDKROOT");
    println!("cargo:rerun-if-env-changed=DEVELOPER_DIR");

    let target = env::var("TARGET")?;
    let rustc = env::var_os("RUSTC").ok_or("missing Cargo environment variable RUSTC")?;
    let output = Command::new(rustc)
        .args(["--print", "deployment-target", "--target", &target])
        .output()?;
    if !output.status.success() {
        return Err("failed to query the Rust macOS deployment target".into());
    }
    let deployment = std::str::from_utf8(&output.stdout)
        .ok()
        .and_then(|value| value.trim().strip_prefix("MACOSX_DEPLOYMENT_TARGET="))
        .ok_or("cannot determine the macOS deployment target")?;
    let arch = match env::var("CARGO_CFG_TARGET_ARCH").as_deref() {
        Ok("aarch64") => "arm64",
        Ok("x86_64") => "x86_64",
        _ => return Err("unsupported macOS architecture".into()),
    };
    let out =
        PathBuf::from(env::var_os("OUT_DIR").ok_or("missing Cargo environment variable OUT_DIR")?);
    let object = out.join("memory_natural.o");
    let archive = out.join("libmemory_natural.a");
    let compiled = Command::new("xcrun")
        .args([
            "clang",
            "-arch",
            arch,
            &format!("-mmacosx-version-min={deployment}"),
            "-fobjc-arc",
            "-Wall",
            "-Wextra",
            "-O2",
            "-c",
            "src/natural.m",
            "-o",
        ])
        .arg(&object)
        .status()?;
    if !compiled.success() {
        return Err("failed to compile the NaturalLanguage bridge".into());
    }
    let archived = Command::new("xcrun")
        .args(["ar", "crs"])
        .arg(&archive)
        .arg(&object)
        .status()?;
    if !archived.success() {
        return Err("failed to archive the NaturalLanguage bridge".into());
    }
    println!("cargo:rustc-link-search=native={}", out.display());
    println!("cargo:rustc-link-lib=static=memory_natural");
    println!("cargo:rustc-link-lib=framework=Foundation");
    println!("cargo:rustc-link-lib=framework=NaturalLanguage");
    Ok(())
}
