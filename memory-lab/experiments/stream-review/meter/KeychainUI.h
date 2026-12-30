// The existing generic password is in the macOS login (file-based) keychain.
// LAContext alone does not silence that keychain. Limit the legacy switch to
// this dedicated helper and set it on the thread performing the lookup.
#include <Security/Security.h>
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
static inline OSStatus YunXiKeychainInteraction(Boolean allowed) {
    return SecKeychainSetUserInteractionAllowed(allowed);
}
static inline CFStringRef YunXiNoKeychainUI(void) { return kSecUseAuthenticationUIFail; }
#pragma clang diagnostic pop
