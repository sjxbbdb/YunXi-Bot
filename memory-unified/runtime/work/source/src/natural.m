#import <Foundation/Foundation.h>
#import <NaturalLanguage/NaturalLanguage.h>

typedef void (*MemoryWord)(void *, const uint8_t *, size_t, const uint8_t *, size_t);
typedef void (*MemoryVector)(void *, const float *, size_t);

static BOOL contains_han(NSString *word) {
    for (NSUInteger i = 0; i < word.length; i++) {
        UTF32Char scalar = [word characterAtIndex:i];
        if (CFStringIsSurrogateHighCharacter(scalar) && i + 1 < word.length) {
            UniChar low = [word characterAtIndex:i + 1];
            if (CFStringIsSurrogateLowCharacter(low)) {
                scalar = CFStringGetLongCharacterForSurrogatePair(scalar, low);
                i++;
            }
        }
        if ((scalar >= 0x3400 && scalar <= 0x4DBF) ||
            (scalar >= 0x4E00 && scalar <= 0x9FFF) ||
            (scalar >= 0xF900 && scalar <= 0xFAFF) ||
            (scalar >= 0x20000 && scalar <= 0x323AF) || scalar == 0x3007) {
            return YES;
        }
    }
    return NO;
}

static NSData *pinyin_data(NSString *word) {
    if (!contains_han(word)) {
        return nil;
    }
    NSString *latin = [word stringByApplyingTransform:NSStringTransformMandarinToLatin reverse:NO];
    if (latin == nil || contains_han(latin)) {
        return nil;
    }
    NSString *decomposed = latin.lowercaseString.decomposedStringWithCanonicalMapping;
    NSMutableData *result = [NSMutableData dataWithCapacity:decomposed.length];
    for (NSUInteger i = 0; i < decomposed.length; i++) {
        UniChar letter = [decomposed characterAtIndex:i];
        if ((letter >= 'a' && letter <= 'z') || (letter >= '0' && letter <= '9')) {
            uint8_t byte = letter;
            [result appendBytes:&byte length:1];
        } else if (letter == 0x0308 && result.length > 0) {
            uint8_t *bytes = result.mutableBytes;
            // Preserve the pinyin distinction between u and ü after tone removal.
            if (bytes[result.length - 1] == 'u') {
                bytes[result.length - 1] = 'v';
            }
        }
    }
    return result;
}

static void emit_words(NSString *text, void *context, MemoryWord emit, BOOL needs_pinyin) {
    if (@available(macOS 10.14, *)) {
        NLTokenizer *tokenizer = [[NLTokenizer alloc] initWithUnit:NLTokenUnitWord];
        [tokenizer setLanguage:NLLanguageSimplifiedChinese];
        tokenizer.string = text;
        [tokenizer enumerateTokensInRange:NSMakeRange(0, text.length)
                              usingBlock:^(NSRange range, NLTokenizerAttributes flags, BOOL *stop) {
            (void)flags;
            (void)stop;
            @autoreleasepool {
                NSString *word = [text substringWithRange:range];
                NSData *bytes = [word dataUsingEncoding:NSUTF8StringEncoding];
                NSData *pinyin = needs_pinyin ? pinyin_data(word) : nil;
                if (bytes.length > 0) {
                    emit(context, bytes.bytes, bytes.length, pinyin.bytes, pinyin.length);
                }
            }
        }];
    }
}

API_AVAILABLE(macos(10.15))
static NLEmbedding *sentence_model(void) {
    static NLEmbedding *model;
    static dispatch_once_t once;
    if (@available(macOS 11.0, *)) {
        dispatch_once(&once, ^{
            @try {
                model = [NLEmbedding sentenceEmbeddingForLanguage:NLLanguageSimplifiedChinese];
            } @catch (NSException *exception) {
                model = nil;
            }
        });
    }
    return model;
}

API_AVAILABLE(macos(10.15))
static NLEmbedding *word_model(void) {
    static NLEmbedding *model;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        @try {
            model = [NLEmbedding wordEmbeddingForLanguage:NLLanguageSimplifiedChinese];
        } @catch (NSException *exception) {
            model = nil;
        }
    });
    return model;
}

API_AVAILABLE(macos(10.15))
static void emit_vector(NLEmbedding *model, NSString *text, size_t expected,
                        void *context, MemoryVector emit) {
    float values[640];
    BOOL found = NO;
    @try {
        // Avoid sharing concurrent lookups on an instance whose thread safety
        // is unspecified. The callback runs after releasing its lock.
        @synchronized (model) {
            if (model.dimension == expected) {
                found = [model getVector:values forString:text];
            }
        }
    } @catch (NSException *exception) {
        found = NO;
    }
    if (found) {
        emit(context, values, expected);
    }
}

void memory_natural_analyze(const uint8_t *utf8, size_t length, void *context,
                            MemoryWord word, MemoryVector vector, int tokens, int sentence) {
    @autoreleasepool {
        NSString *text = [[NSString alloc] initWithBytes:utf8 length:length encoding:NSUTF8StringEncoding];
        if (text.length == 0) {
            return;
        }
        // Existing Rust clients request pinyin (1). The vector reader needs only tokens (2).
        if (tokens) { emit_words(text, context, word, tokens == 1); }
        if (!sentence) { return; }
        if (@available(macOS 11.0, *)) {
            emit_vector(sentence_model(), text, 640, context, vector);
        }
    }
}

void memory_natural_word_vector(const uint8_t *utf8, size_t length, void *context,
                                MemoryVector vector) {
    @autoreleasepool {
        NSString *text = [[NSString alloc] initWithBytes:utf8 length:length encoding:NSUTF8StringEncoding];
        if (@available(macOS 10.15, *)) {
            if (text.length > 0) {
                emit_vector(word_model(), text, 300, context, vector);
            }
        }
    }
}

int memory_natural_has_word_model(void) {
    @autoreleasepool {
        if (@available(macOS 10.15, *)) {
            return word_model().dimension == 300;
        }
        return 0;
    }
}
