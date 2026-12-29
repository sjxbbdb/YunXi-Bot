// One allow-list for the picker, manager and HTTP adapter. An unlisted model can
// still be used by name, without guessing what reasoning parameters it accepts.
enum ModelCatalog {
  private static let fixed = ["default", "low", "medium", "high", "xhigh", "max"]
  private static let options: [(String, String, [String])] = [
    ("openai", "gpt-6.2-sol", fixed),
    ("openai", "gpt-6.2-astra", fixed),
    ("openai", "gpt-6.3-astra", fixed),
    ("openai", "gpt-6.1-terra", ["default", "none"] + Array(fixed.dropFirst())),
    ("openai", "gpt-6-luna", ["default", "none"] + Array(fixed.dropFirst())),
    ("deepseek", "deepseek-flash", ["default", "disabled", "low", "high", "max"]),
    ("deepseek", "deepseek-v4-pro", ["default", "disabled", "low", "high", "max"]),
    ("codex", "gpt-6.2-sol", fixed),
    ("codex", "gpt-6.2-astra", fixed),
    ("codex", "gpt-6.3-astra", fixed),
    ("codex", "gpt-6.1-sol", fixed),
    ("codex", "gpt-6-luna", fixed),
  ]

  static var entries: [[String: Any]] {
    options.map { ["provider": $0.0, "model": $0.1, "efforts": $0.2] }
  }

  static func supports(provider: String, model: String, effort: String) -> Bool {
    guard let option = options.first(where: { $0.0 == provider && $0.1 == model }) else {
      return effort == "default" && options.contains(where: { $0.0 == provider })
    }
    return option.2.contains(effort)
  }
}
