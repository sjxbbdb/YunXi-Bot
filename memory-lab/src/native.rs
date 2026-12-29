#[derive(Clone, Debug, Default)]
pub(crate) struct Analysis {
    pub words: Vec<String>,
    pub vector: Vec<f32>,
    pub pinyin: Vec<String>,
}

pub(crate) fn analyze(text: &str) -> Analysis {
    platform::analyze(text, true, true)
}

pub(crate) fn tokenize(text: &str) -> Analysis {
    platform::analyze(text, true, false)
}
pub(crate) fn sentence_vector(text: &str) -> Vec<f32> {
    platform::analyze(text, false, true).vector
}
pub(crate) fn word_vector(text: &str) -> Vec<f32> {
    platform::word_vector(text)
}

pub(crate) fn word_model_available() -> bool {
    platform::word_model_available()
}

#[cfg(not(target_os = "macos"))]
mod platform {
    use super::Analysis;

    pub(super) fn word_model_available() -> bool {
        false
    }

    pub(super) fn analyze(_: &str, _: bool, _: bool) -> Analysis {
        Analysis::default()
    }

    pub(super) fn word_vector(_: &str) -> Vec<f32> {
        Vec::new()
    }
}

#[cfg(target_os = "macos")]
mod platform {
    use super::Analysis;
    use std::{ffi::c_void, slice, str};

    type WordCallback = extern "C" fn(*mut c_void, *const u8, usize, *const u8, usize);
    type VectorCallback = extern "C" fn(*mut c_void, *const f32, usize);

    pub(super) fn word_model_available() -> bool {
        // No borrowed memory crosses this call.
        unsafe { memory_natural_has_word_model() != 0 }
    }

    unsafe extern "C" {
        fn memory_natural_has_word_model() -> std::ffi::c_int;
        fn memory_natural_analyze(
            text: *const u8,
            length: usize,
            context: *mut c_void,
            word: WordCallback,
            vector: VectorCallback,
            tokens: std::ffi::c_int,
            sentence: std::ffi::c_int,
        );
        fn memory_natural_word_vector(
            text: *const u8,
            length: usize,
            context: *mut c_void,
            vector: VectorCallback,
        );
    }

    pub(super) fn analyze(text: &str, tokens: bool, sentence: bool) -> Analysis {
        let mut result = Analysis::default();
        if !text.trim().is_empty() {
            // The bridge reads text and uses the context only during this call.
            unsafe {
                memory_natural_analyze(
                    text.as_ptr(),
                    text.len(),
                    (&raw mut result).cast(),
                    receive_word,
                    receive_vector,
                    tokens.into(),
                    sentence.into(),
                );
            }
        }
        result
    }

    pub(super) fn word_vector(text: &str) -> Vec<f32> {
        let mut result = Analysis::default();
        if !text.trim().is_empty() {
            // The bridge reads text and uses the context only during this call.
            unsafe {
                memory_natural_word_vector(
                    text.as_ptr(),
                    text.len(),
                    (&raw mut result).cast(),
                    receive_vector,
                );
            }
        }
        result.vector
    }

    extern "C" fn receive_word(
        context: *mut c_void,
        word: *const u8,
        word_len: usize,
        pinyin: *const u8,
        pinyin_len: usize,
    ) {
        // The bridge keeps both byte ranges alive and supplies our exclusive context.
        unsafe {
            let Some(word) = copy_utf8(word, word_len) else {
                return;
            };
            let pinyin = copy_utf8(pinyin, pinyin_len).unwrap_or_default();
            let result = &mut *context.cast::<Analysis>();
            result.words.push(word);
            result.pinyin.push(pinyin);
        }
    }

    unsafe fn copy_utf8(ptr: *const u8, len: usize) -> Option<String> {
        if len == 0 {
            return Some(String::new());
        }
        // The caller borrows the bytes from an NSData valid through the callback.
        str::from_utf8(unsafe { slice::from_raw_parts(ptr, len) })
            .ok()
            .map(str::to_owned)
    }

    extern "C" fn receive_vector(context: *mut c_void, values: *const f32, len: usize) {
        // The bridge supplies an initialized stack buffer and our exclusive context.
        let values = unsafe { slice::from_raw_parts(values, len) };
        let norm = values
            .iter()
            .map(|&v| f64::from(v).powi(2))
            .sum::<f64>()
            .sqrt();
        if norm.is_finite() && norm > 0.0 {
            let result = unsafe { &mut *context.cast::<Analysis>() };
            result.vector = values
                .iter()
                .map(|&v| (f64::from(v) / norm) as f32)
                .collect();
        }
    }
}

#[cfg(all(test, target_os = "macos"))]
mod tests {
    use super::{analyze, word_vector};

    #[test]
    fn separating_tokenization_and_sentence_scoring_preserves_native_results() {
        let s = "一只白猫睡在窗台上。";
        let all = analyze(s);
        let words = super::tokenize(s);
        assert_eq!(words.words, all.words);
        assert_eq!(words.pinyin, all.pinyin);
        assert!(words.vector.is_empty());
        assert_eq!(super::sentence_vector(s), all.vector);
    }

    #[test]
    fn preserves_word_and_pinyin_alignment() {
        let result = analyze("女儿把 USB 放在绿色桌上。");
        assert_eq!(result.words.len(), result.pinyin.len());
        let lookup = |word: &str| {
            result
                .words
                .iter()
                .position(|value| value == word)
                .map(|index| result.pinyin[index].as_str())
        };
        assert_eq!(lookup("女儿"), Some("nver"));
        assert_eq!(lookup("USB"), Some(""));
        assert_eq!(lookup("绿色"), Some("lvse"));
        assert_unit_or_missing(&result.vector, 640);
    }

    #[test]
    fn retains_tail_tokens_beyond_typical_sentence_length() {
        let text = format!("{}水晶", "池塘里的小鱼。".repeat(256));
        let result = analyze(&text);
        assert_eq!(result.words.last().map(String::as_str), Some("水晶"));
        assert_eq!(result.pinyin.last().map(String::as_str), Some("shuijing"));
        assert_unit_or_missing(&result.vector, 640);
    }

    #[test]
    fn normalizes_a_known_word_and_leaves_missing_words_empty() {
        assert_unit_or_missing(&word_vector("自行车"), 300);
        assert!(word_vector(" 	\n ").is_empty());
        assert!(word_vector("XQZ-119-AZQZX").is_empty());
    }

    fn assert_unit_or_missing(vector: &[f32], dimension: usize) {
        if !vector.is_empty() {
            assert_eq!(vector.len(), dimension);
            assert!((vector.iter().map(|v| v * v).sum::<f32>() - 1.0).abs() < 1e-5);
        }
    }
}
