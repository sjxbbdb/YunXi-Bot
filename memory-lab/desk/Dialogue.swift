import Foundation

// A follow-up may help resolve one turn. Never persist unconfirmed or cancelled chat.
struct FollowUp {
  let at: String
  let revision: String
  let hint: String
  let request: String
  let question: String
  let readQuestion: String
  let confirmedID: String

  init(at: String, revision: String, hint: String = "", request: String = "", question: String = "",
       readQuestion: String = "", confirmedID: String = "")
  {
    self.at = at
    self.revision = revision
    self.hint = hint
    self.request = request
    self.question = question
    self.readQuestion = readQuestion
    self.confirmedID = confirmedID
  }

  func continues(_ text: String, at now: String, revision current: String) -> Bool {
    let clock = ISO8601DateFormatter()
    guard current == revision, let past = clock.date(from: at), let present = clock.date(from: now),
      (0...1800).contains(present.timeIntervalSince(past))
    else { return false }
    // Interpret midnight in the caller's zone, including the lab's simulated offset.
    let zone = String(now.suffix(6))
    guard now.hasSuffix("Z") || zone.hasPrefix("+") || zone.hasPrefix("-") else { return false }
    let hours = Int(zone.dropFirst().prefix(2)) ?? 0
    let minutes = Int(zone.suffix(2)) ?? 0
    let seconds =
      now.hasSuffix("Z") ? 0 : (zone.hasPrefix("-") ? -1 : 1) * (hours * 3600 + minutes * 60)
    guard let offset = TimeZone(secondsFromGMT: seconds) else { return false }
    clock.timeZone = offset
    guard clock.string(from: past).prefix(10) == clock.string(from: present).prefix(10) else {
      return false
    }

    let answer = text.trimmingCharacters(in: CharacterSet(charactersIn: "。！!呀啊呢吧"))
    if !confirmedID.isEmpty {
      // No proposal text survives cancellation. Only an explicit, immediate
      // lookup of the already confirmed version can use this identifier.
      return answer.count <= 60
        && Dialogue.matches(answer, "^(?:等等[，,。 ]*)?(?:刚才|刚刚|刚看过的)(?:的)?[这那]条")
        && Dialogue.matches(answer, "(?:目前|现在|当前|库里).{0,9}(?:记|存|写).{0,8}(?:什么|哪|几|多少)")
        && !Dialogue.matches(answer, "换个话题|另外|别查|不要查|别说|不想|忘掉|撤回|删除|置顶|静音|#")
    }
    if !readQuestion.isEmpty {
      return answer.count <= 60
        && !Dialogue.matches(answer, "换个话题|说点别的|另外|先不管|算了|不说这个|再问|删|撤回|记住|记一下|忘掉|收起|更新|修改|改成|置顶|静音|恢复|换成")
        && !Dialogue.declinesStorage(answer)
        && Dialogue.matches(answer, "^(?:我问的是|我指的是|我说的是|前者|后者|那.{1,18}呢|另一|还有那)|(?:刚才|说反了|说错了|拿错了).{0,36}(?:那|这|另|剩|还差).{0,16}(?:哪|什么|几|呢)")
    }
    guard !answer.isEmpty, answer.count <= 48,
      !Dialogue.matches(answer, "换个话题|另外|说点别的|先不管|算了|不说这个|再问|[？?]|在哪|哪儿|怎么|什么时候")
    else { return false }
    if Dialogue.matches(
      answer, "^(只静音|只调整提醒|只归档|只收起来|我指的是|我说的是|是指|说的就是|刚才那|上一条|同一[次件趟]|还是那|就[是选]?[这那]|#[0-9]+)")
    {
      return true
    }
    guard answer.count <= 15, !Dialogue.matches(answer, "[，,。！!；;]") else { return false }
    return question.contains(answer)
      || Dialogue.matches(
        answer, "(那|这)(个|条|件|次|张|盆|份|本|天|边|只|款|人|家|里|种)$|^(前者|后者|第[一二三四五六七八九0-9]+[条个]?|是的|对|不是|没错)$"
      )
      || (answer.hasSuffix("的") && answer.count > 1 && question.contains(answer.dropLast()))
  }
}

enum Dialogue {
  static let facts = ["add", "append", "revise"]

  static func matches(_ value: String, _ pattern: String) -> Bool {
    value.range(of: pattern, options: .regularExpression) != nil
  }

  static func refersToOldRecord(_ text: String) -> Bool {
    matches(text, "(更正|修改|改一下|更新|替换|补充).{0,8}(之前|原来|那条|这条|记录|记忆)|说错了|说反了")
  }

  static func declinesStorage(_ text: String) -> Bool {
    matches(text, "(?:别|不要|不用|不许|不必|禁止|无需|不想|不需要|不能|不准|不再|不)(?:再|给我|帮我|替我)?(?:把[^。！？；，,!?;]{1,24}?)?(?:记(?!得)|存|保存|记录|写入|留档)")
  }

  // A veto on one sentence must also protect its source bytes. Only
  // disjoint, explicitly marked statements have an unambiguous scope.
  static func independentFact(_ raw: String) -> String? {
    let parts = raw.matches(of: #/[^。！？!?；;\n]+[。！？!?；;]?/#).map { clean(String($0.output)) }
    let refused = parts.filter(declinesStorage)
    guard !refused.isEmpty,
      refused.allSatisfy({ part in
        !matches(part, "刚才|上一|前面|前边|全[部文]|整[条段]|都别|都不要|以上|下面|后面|接下来")
          && matches(part, "^.{2,}[，,].*(?:别|不|禁止|无需)")
      })
    else { return nil }
    let choices = parts.filter {
      !declinesStorage($0)
        && !matches($0, "假如|假设|要是|也许|可能|想象|开玩笑|[？?]")
        && matches($0, "记住|记下|记一下|记好|保存|存下|改一下|更正|改成|更新|补充")
    }
    guard choices.count == 1, let choice = choices.first,
      raw.components(separatedBy: choice).count == 2
    else { return nil }
    return choice
  }

  static func aside(_ text: String) -> String? {
    guard let question = text.split(whereSeparator: { "。！!；;\n".contains($0) }).last.map({ clean(String($0)) }),
      question.count <= 120, question.hasSuffix("？") || question.hasSuffix("?"),
      matches(question, "^(对了|顺便|另外).{1,45}(?:可以|能不能|还能|怎么|能否)"),
      !matches(question, "记[忆得住]|帮我|之前|上次|刚才|[删改]|发给|支付|下单"), !declinesStorage(question)
    else { return nil }
    return question
  }

  static func needsItineraryChoice(_ text: String) -> Bool {
    matches(text, "先(?:去|到|在).{1,32}(?:再|之后|然后|接着|随后)(?:去|到|在).{1,28}[。，,]")
      && matches(text, "(?:带的|用的|要带|拿的).{1,6}(?:放哪|放在哪|在哪|搁哪)")
      && !matches(text, "分别|各自|第一|第二|前者|后者|两个|都放|都在|晚点|先用|后用")
  }

  static func needsOrder(_ text: String) -> Bool {
    matches(text, "最后|最终|最近一次|先后|哪次在前|哪次在后")
  }

  static func unclearOrder(_ text: String) -> Bool {
    matches(text, "(?:先后|顺序|谁先谁后|哪次在[前后]|哪个在[前后]).{0,12}(?:记不清|不记得|忘了|不确定|说不清|不明|无法确认)|(?:记不清|不记得|忘了|不确定|说不清|无法确认).{0,12}(?:先后|顺序|谁先谁后|哪次在[前后])")
  }

  // A passing wish is not a commitment. Leave explicit saves, repeated
  // preferences and actual arrangements to normal fact verification.
  static func passingWish(_ text: String) -> Bool {
    guard matches(text, #"(?:^|[，。！？,!?；;\s]|我|突然|好|真|只|有点|现在|今天|今晚|这会儿|好像)(?:不太|很|好|就)?想(?!起|到|想|问|查|找|知道|确认|改|更|记|补|删|把|让|请)."#)
    else { return false }
    return !matches(text, "记下|记住|记录|记一下|存下|保存|提醒|更正|更新|改成|补充|说错|以后|平时|长期|每[天晚月年周次]|通常|总是|习惯|一直|决定|说好|约[好定了]|定[好下来]|安排好|订[好了]|已经|放在|收在|改到|[0-9一二三四五六七八九十]点")
  }

  // Keep a durable preference separately from a trailing, incidental
  // activity. The returned prefix is also used to bind the source bytes.
  static func proposedFact(_ body: String) -> String {
    guard let end = body.firstIndex(where: { "。！!".contains($0) }) else { return body }
    let statement = String(body[...end])
    let tail = clean(String(body[body.index(after: end)...]))
    guard matches(statement, "以后|长期|平时|一直|习惯|每[天周月次]|通常"),
      matches(tail, "^(今天|刚才|现在|这会儿|临时).{0,40}(先去|先走|去买|出去|想去)"),
      !matches(tail, "记下|记住|保存|提醒|约好|说好|以后|每次|下次|改成|别忘"),
      !matches(body, "全部记|一起记|整段|整条")
    else { return body }
    return statement
  }

  // A date in a reason or a record title does not schedule an unmute.
  // Keep the preview open-ended unless the user attached a time to muting.
  static func timedMute(_ text: String) -> Bool {
    let duration = "(?:[0-9一二两三四五六七八九十]+(?:个)?(?:分钟|小时|天|周|星期|月)|今天|这周|本周|本月|今晚|明天|这两天)"
    let command = "(?:静音|禁提|别(?:再|主动)?提|不要(?:再|主动)?提|别提醒|不提醒|不主动提)"
    return matches(text, command + "(?:到|至|[，, ]*(?:直到|到|截止|截至)|" + duration + ")")
      || matches(text, duration + "(?:内|期间|先|都|暂时|，|,| )*" + command)
      || matches(text, "(?:到|截至|直到)[^。，,；;]{1,18}(?:为止|之前|以后再提|前别|再提醒|解除静音)")
  }

  static func compares(_ text: String) -> Bool {
    matches(text, "分别|对比|比较|各自|各在哪|都在哪|两处|两个地方|区别|所有记录")
  }

  // With a short, shared name and no distinguishing user clue, even the
  // first-ranked record is a guess. Ask before sending both sets of details.
  static func unresolvedName(_ hits: [Fields], request: String) -> Bool {
    guard hits.count > 1, request.count <= 14, !compares(request),
      !matches(request, "#[0-9]+|哪些|都有|每一个|全[部都]")
    else { return false }
    let clues = pairs(request)
    let overlaps = hits.map { pairs($0["text"] ?? "").intersection(clues) }
    guard let best = overlaps.max(by: { $0.count < $1.count }), !best.isEmpty else { return false }
    return overlaps.filter { $0 == best }.count > 1
  }

  // A homonym is not a reason to include both records. Use the user's
  // actual clues, not extra details supplied by a generated query. Retain
  // independent clues and explicit comparisons, including multiple targets.
  static func focused(_ hits: [Fields], request: String) -> [Fields] {
    guard hits.count > 1, !compares(request)
    else { return hits }
    let terms = pairs(request)
    let overlaps = hits.map { row -> Set<String> in
      let main = (row["text"] ?? "").replacingOccurrences(
        of: "[。；，](?:不是|别拿|别和|不要和|跟.{1,30}(?:两码事|没关系)).*$",
        with: "", options: .regularExpression)
      return pairs(main).intersection(terms)
    }
    let strongest = overlaps.map(\.count).max() ?? 0
    guard strongest >= 2 else { return hits }
    return hits.indices.compactMap { i in
      let clues = overlaps[i]
      if overlaps.contains(where: { clues.isStrictSubset(of: $0) }) { return nil }
      return hits[i]
    }
  }

  private static let placement = "(?:放|搁|塞|藏|收|摆|挂|存)(?:好|了)?(?:在|到|进|回)"

  // If the two routing passes disagree, a concrete, independent statement
  // can still be offered for review. Do not infer or rewrite a location.
  static func newPlacement(_ text: String, pool: [Fields]) -> String? {
    guard !refersToOldRecord(text),
      !matches(text, "(?i)[？?]|别|不|没|忘掉|撤回|保密|秘密|密码|密钥|验证码|口令|凭证|token"),
      !matches(text, "可能|猜|也许|听说|好像|想|希望|计划|打算|准备|如果|假[如设]|举例|比如|应该|大概|似乎|据说|据称|说是|据传"),
      !matches(text, "改|以前|曾经|之前|原来|[吗么吧]([。！!]|$)")
    else { return nil }
    let parts = text.matches(of: #/[^。！？!?；;\n]+[。！？!?；;]?/#)
      .map { clean(String($0.output)) }.filter { matches($0, placement) }
    guard parts.count == 1, let body = parts.first, body.count <= 100,
      !matches(body, "否|[，,：:“”]|要|将|可以|请|让|建议"),
      let verb = body.range(of: placement, options: .regularExpression),
      body[verb.upperBound...].filter({ $0.isLetter || $0.isNumber }).count >= 2
    else { return nil }
    let item = String(body[..<verb.lowerBound].suffix(2))
    guard item.count == 2, !pool.contains(where: { ($0["text"] ?? "").contains(item) })
    else { return nil }
    return body
  }

  // A tentative match must come from one visible sentence and an explicit
  // location query. Never turn a lexical overlap into a confirmed answer.
  static func possiblePlace(_ body: String, request: String) -> String? {
    guard asksPlace(request), !asksTime(request), !compares(request),
      !matches(request, "别提|不要|不想|除了|不是|失效|过期|还有效|更新|改[过完]后|最新|更正|谁|以及"),
      body.split(whereSeparator: { "。！？!?；;\n".contains($0) }).count == 1,
      !matches(body, "没|不|别|可能|也许|听说|似乎|密码|密钥|验证码|口令"),
      let verb = body.range(of: placement, options: .regularExpression),
      pairs(String(body[..<verb.lowerBound])).intersection(pairs(request)).count >= 3
    else { return nil }
    // After a comma accept only an implicit subject or a pronoun, not
    // a different item's location in the same sentence.
    let prefix = body[..<verb.lowerBound]
    if let comma = prefix.lastIndex(where: { "，,".contains($0) }),
      !matches(String(prefix[prefix.index(after: comma)...]), "^(?:.{1,6}(?:后|时))?(?:再|记得|就)?(?:把它|给它|它)?$")
    { return nil }
    let destination = body[verb.lowerBound...].prefix { !"，,。！？!?；;\n".contains($0) }
    guard destination.count <= 36, destination.endIndex >= verb.upperBound,
      destination[verb.upperBound...].count >= 2,
      !matches(String(destination[verb.upperBound...]), placement + "|然后|顺便|另外|以及|还有")
    else { return nil }
    return String(destination)
  }

  static func asksPlace(_ request: String) -> Bool {
    matches(request, "放哪|搁哪|收哪|藏哪|存哪|去哪|在哪|从哪|寄哪|送哪|哪里|哪儿|哪边|位置|去向|放在什么地方")
  }

  static func asksTime(_ request: String) -> Bool {
    matches(request, "几点|几时|什么时候|啥时候|哪天|哪一天|几号|多久|时间|日期|周几|星期几")
  }

  static func specificDetail(_ request: String) -> Bool {
    asksPlace(request) || asksTime(request) || matches(request, "第[一二三四五六七八九十0-9]+[份批件次]")
  }

  // A quote must be one contiguous span from the approved source. A
  // location clause can stand alone once the item and its place are present.
  // Separately requested details and multipart descriptions stay together.
  static func quoteSpan(_ raw: String, request: String) -> Substring {
    if matches(request, "完整的?原[话文句]|全[文句]|整[条段句]|一字不[漏差]|全部原话"),
      !matches(request, "(别|不要|不用|不必|无需|禁止|不要再).{0,8}(整|全)|只[要引看给]")
    { return raw[...] }
    let place = asksPlace(request)
    let time = asksTime(request)
    if compares(request) || (place && time)
      || ((place || time) && matches(request, "谁|什么[人物]|找哪|多少钱|多少[元钱]|还有什么|有什么|叫什么|怎么走|哪位|以及|顺便|、"))
    { return raw[...] }
    let clues = pairs(request)
    func overlap(_ part: Substring) -> Int { pairs(String(part)).intersection(clues).count }
    var sentences = [Substring]()
    var start = raw.startIndex
    for i in raw.indices where "。！？!?；;\n".contains(raw[i]) {
      let end = raw.index(after: i)
      sentences.append(raw[start..<end])
      start = end
    }
    if start < raw.endIndex { sentences.append(raw[start...]) }
    let linked = sentences.filter { overlap($0) > 0 }
    var span = linked.count == 1 ? linked[0] : raw[...]
    let clauses = span.split(whereSeparator: { "，,".contains($0) })
    if matches(request, "几个字|那一小段|只引|只摘|那个词"),
      let best = clauses.max(by: { overlap($0) < overlap($1) }),
      overlap(best) > 0, clauses.filter({ overlap($0) == overlap(best) }).count == 1
    { return best }
    if let index = request.firstMatch(of: #/第[一二三四五六七八九十0-9]+[份批件次]/#),
      let clause = clauses.first(where: { $0.contains(index.output) }),
      clauses.filter({ $0.contains(index.output) }).count == 1,
      clauses.filter({ matches(String($0), "第[一二三四五六七八九十0-9]+[份批件次]") }).count > 1
    { return clause }
    for (i, clause) in clauses.enumerated() where overlap(clause) > 0 {
      // An activity or object name can contain a storage verb. Only cut
      // after a directional phrase or a locative predicate, not that verb.
      let location = matches(String(clause),
        "(?:放|搁|塞|藏|收|留|寄|摆|挂|装|送)(?:好|了)?(?:在|于|到|进|回|去|往).{2,}|在.{1,40}(?:里|边|旁|侧|内|外|前|后|上|下|楼|层|格|门|路|站|室|区|馆|院|店|桥|号)[了呢啊。！？]*$")
      let answered = (place && location)
        || (time && matches(String(clause), "周[一二三四五六日天]|星期|[一二三四五六七八九十0-9][号日点]|早上|午后|明天|晚上"))
      if answered && clauses.dropFirst(i + 1).allSatisfy({ overlap($0) == 0 }) {
        // If this is the subject's own clause, don't include a preceding aside.
        if clauses.prefix(i).allSatisfy({ overlap($0) == 0 }) { return clause }
        return span[..<clause.endIndex]
      }
      if let next = clauses.dropFirst(i + 1).first, overlap(next) == 0,
        matches(String(next), "^(?:另外|还有|顺便|至于|另一个|对了)|^.{1,16}(?:里|上|边|旁|下)还")
      {
        span = span[..<clause.endIndex]
        break
      }
    }
    return span
  }

  // "Show the bin" and "restore from the bin" share nouns, but only the
  // latter can open a preview. A negative or a status question is read-only.
  static func requestsRestore(_ text: String) -> Bool {
    matches(text, "恢复|还原|放回[去来]?|找回[来]?|移回|捡回[来]?")
      && !matches(text, "(先别|别|勿|不|没|禁止|暂缓|无需|取消).{0,8}(恢复|还原|放回|找回|移回|捡回)|是否|已经|能否|怎么恢复|如何恢复|恢复了[没吗么]|恢复过|只想看|只看|能恢复吗|都恢复|全部|所有|[两二三四五六七八九十多2-9]条")
  }

  static func mentionsBin(_ text: String) -> Bool {
    matches(text, "废纸篓|垃圾[桶箱]|回收站|丢[进掉]|扔[进掉]|收起|删[除掉]|暂存|归档|移走|移出")
  }

  // Archive dates refer to removal, not creation. A relative date can narrow
  // the candidates, but must never override an explicit record number.
  static func restoreTarget(_ text: String, chosen: Fields, pool: [Fields], at: String) -> Bool {
    let numbers = Set(text.matches(of: #/#[0-9]+/#).map { String($0.output) })
    if !numbers.isEmpty, numbers != [chosen["number"] ?? ""] { return false }
    let offsets = ["今天": 0, "昨天": 1, "前天": 2, "大前天": 3,
      "一天前": 1, "两天前": 2, "三天前": 3, "四天前": 4, "五天前": 5, "六天前": 6, "七天前": 7]
    var candidates = pool
    if let match = text.firstMatch(of: #/(大前天|前天|昨天|今天|[一两三四五六七]天前|[0-9]+天前)(?:刚|才|被我|我|不小心|误|\s){0,4}(?:删|丢|收|移|扔|放进|归档|暂存)/#) {
      let term = String(match.1)
      let clock = ISO8601DateFormatter()
      let zone = String(at.suffix(6))
      guard let days = offsets[term] ?? Int(term.dropLast(2)), days <= 36600,
        let now = clock.date(from: at),
        let offset = at.hasSuffix("Z") ? TimeZone(secondsFromGMT: 0) : TimeZone(identifier: "GMT" + zone)
      else { return false }
      var calendar = Calendar(identifier: .gregorian)
      calendar.timeZone = offset
      guard let target = calendar.date(byAdding: .day, value: -days, to: now) else { return false }
      candidates = pool.filter { row in
        guard let date = clock.date(from: row["trashedAt"] ?? "") else { return false }
        return calendar.isDate(date, inSameDayAs: target)
      }
      guard candidates.contains(where: { $0["id"] == chosen["id"] }) else { return false }
    }
    if !numbers.isEmpty || candidates.count == 1 { return true }
    let clues = pairs(text).intersection(pairs(chosen["text"] ?? ""))
    return !clues.isEmpty && !needsTarget(text, chosen: chosen, pool: candidates, removing: false)
  }

  static func questionsCurrentEvidence(_ reply: String) -> Bool {
    matches(reply, "没(有)?(查到|找到|看到|检索到|搜到|记录|这条|更新)|找不到|查不到|不确定|无法确认|不能确认|不能确定|不知道")
  }

  // The CLI details remain available in the evidence pane. Do not repeat
  // expired content or suggest that removing a deadline fixes missing evidence.
  static func explainPolicy(_ output: String, current: Bool) throws -> String {
    guard let line = output.split(separator: "\n").last else { throw Failure("缺少记忆状态。") }
    let fields = line.split(separator: " ")
    guard fields.count == 10, fields[0] == "置顶", fields[2] == "禁提",
      fields[4] == "已过期", fields[6] == "明确回查", fields[8] == "主动候选",
      let pinned = Bool(String(fields[1])), let muted = Bool(String(fields[3])),
      let expired = Bool(String(fields[5])), let explicit = Bool(String(fields[7])),
      let ambient = Bool(String(fields[9])), explicit == current
    else { throw Failure("无法核对记忆状态，请刷新后重试。") }
    var message = expired ? "这条记录已过期，不能再当作当前依据。" :
      (current ? "这条记录目前有效，主动问我时可以查到。" : "这条记录的依据已经不足，不能再当作当前依据。")
    if muted { message += "我不会主动提起它。" }
    else if current { message += ambient ? "聊到相关话题时，我可能会提起它。" : "目前我不会主动提起它。" }
    if pinned { message += "这条记录已置顶。" }
    return message
  }

  // Limit the extra read to records that actually share event clues. A
  // rephrased question may have no bigram in common with the saved utterance.
  static func evidenceCandidates(
    _ choices: [Fields], request: String, query: String, source: Bool = false
  ) -> [Fields] {
    let terms = pairs(request).union(pairs(query))
    let stops = Set("我你他她们的是了和就有在给跟那这想也说一下上个为去原话以前哪里天怎么多少时间地点什么还能吗呢呀吧要记得之前现在最内容具体帮当时看看查叫从把到")
    let letters = Set((request + query).filter { $0.isLetter || $0.isNumber }).subtracting(stops)
    // A repeated one-character verb can survive a paraphrase even when a
    // different memory matches a longer, incidental place name.
    let repeated = source ? Set(letters.filter { letter in
      letter.isLetter && request.filter { $0 == letter }.count >= 2
    }) : []
    var scores: [(Int, Int, Fields)] = []
    for (index, row) in choices.enumerated() {
      let value = row["text"] ?? ""
      let n = terms.intersection(pairs(value)).count
      let bonus = repeated.isDisjoint(with: value) ? 0 : 1
      let rank = n + bonus > 0 ? 100 + n + bonus : letters.intersection(Set(value)).count
      scores.append((rank, index, row))
    }
    scores.sort { a, b in a.0 == b.0 ? a.1 < b.1 : a.0 > b.0 }
    let threshold = (scores.first?.0 ?? 0) > 100 ? 101 : 1
    return scores.filter { $0.0 >= threshold }.prefix(3).map { $0.2 }
  }

  // Only use an event date to break a tie on an explicit history read. Check
  // every tied record, including older revisions, never the ISO log timestamps.
  static func uniqueDatedHistory(
    _ request: String, chosen: Fields, pool: [Fields], checked: [Fields]
  ) -> Bool {
    guard matches(request, "哪天|哪一天|几月|几号|哪一日|日期"),
      !matches(request, "#[0-9]+")
    else { return false }
    let shared = pairs(request).intersection(pairs(chosen["text"] ?? ""))
    guard shared.count >= 2 else { return false }
    let tied = pool.filter { shared.isSubset(of: pairs($0["text"] ?? "")) }
    let date = #"[0-9一二三四五六七八九十]{1,2}月[0-9一二三四五六七八九十]{1,3}[日号]|(?:星期|周)[一二三四五六日天]"#
    for row in tied {
      guard let facts = checked.first(where: { $0["id"] == row["id"] })?["evidence"],
        facts.count < 1800, matches(facts, date) == (row["id"] == chosen["id"])
      else { return false }
    }
    return tied.count > 1
  }

  // A model cannot turn a question, a negation or a reminder preference into removal.
  static func removalRequested(_ text: String, op: String) -> Bool {
    if matches(text, "(别|勿|不想|不要|不用|不能|不许|禁止|不要再|不必).{0,4}(删|收起|归档|撤回|忘掉|移出|移到|扔)") { return false }
    if matches(text, "(了没|了吗|了么|过吗|过没|了没有|是不是|是否|有没有|为什么|谁把|啥时候|什么时候|还能找|我上次)") { return false }
    if op == "trash" {
      return matches(text, "收起|收着|归档|暂存|放起来|回收站|废纸篓|垃圾桶|扔掉|删|移走|移出|撤下|先藏")
    }
    return matches(text, "撤回|抹掉|抹去|忘掉|忘记|忘了|删|清除|擦掉|去掉|不想留|不要留")
  }

  static func wholeRequested(_ text: String) -> Bool {
    !matches(text, "其中|部分|一段|半句|几个字|保留|留下|其余|其他|只(删|撤|忘|抹)")
      && matches(text, "整(条|件|段|个)|全部内容|连同历史|(?:忘掉|忘记|撤回|抹掉)(?:这|那)(条|件事)(记录|记忆)?[吧啊。！!？?]*$")
  }

  static func fragmentMatches(_ fragment: String, note: String, request: String, stored: String)
    -> Bool
  {
    if fragment.isEmpty { return false }
    // A literal quoted by the user must not silently become a different span.
    let quotes = request.matches(of: #/[“「‘"]([^”」’"]+)[”」’"]/#).map { String($0.1) }
    if !quotes.isEmpty { return quotes.count == 1 && quotes[0] == fragment }
    // A positional description isn't a quote. Require the requested half in a
    // two-clause record, and validate the actual proposed bytes before preview.
    if let half = request.firstMatch(of: #/(?:忘掉|忘记|删掉|删除|撤回|抹掉)(?:这句的|那句的|其中的|它的)?(前|后)半句/#) {
      let punctuation = CharacterSet(charactersIn: "，,；;。！？!?")
      let clauses = stored.components(separatedBy: punctuation).map(clean).filter { !$0.isEmpty }
      guard clauses.count == 2, stored.contains(fragment) else { return false }
      let wanted = clauses[half.1 == "前" ? 0 : 1]
      return wanted == clean(fragment.trimmingCharacters(in: punctuation))
    }
    if !note.isEmpty && request.contains(note) {
      return note == fragment || (fragment.contains(note) && request.contains(fragment))
    }
    return true
  }

  static func mixedScope(_ text: String) -> Bool {
    matches(text, "提醒|通知|静音|[不别勿停].{0,6}(主动|提起|再提|提及|说起)")
      && matches(text, "收起|收起来|收着|归档|暂存|回收站|废纸篓|扔掉|删|移走|移出|撤回|忘掉|忘了它")
  }

  // Literal overlap is local evidence, never an authorization. Ignore separators and
  // generic command words so that two equally plausible objects stay ambiguous.
  static func pairs(_ s: String) -> Set<String> {
    let chars = s.lowercased()
    var result = Set<String>()
    for (a, b) in zip(chars, chars.dropFirst())
    where (a.isLetter || a.isNumber) && (b.isLetter || b.isNumber) {
      result.insert(String([a, b]))
    }
    return result.subtracting([
      "那条", "这条", "记录", "记忆", "之前", "现在", "里面", "帮我", "一下", "这个", "那个", "收起", "起来", "位置", "地方",
      "放在", "时间", "给我", "原来", "我的", "东西", "那天", "今天", "昨天", "明天",
    ])
  }

  // Check the entire eligible partition, not just the model's top eight candidates.
  static func needsTarget(_ text: String, chosen: Fields, pool: [Fields], removing: Bool) -> Bool {
    let numbers = text.matches(of: #/#[0-9]+/#).map { String($0.output) }
    if !numbers.isEmpty { return Set(numbers) != [chosen["number"] ?? ""] }
    if removing && matches(text, "不确定|说不[上清]|分不清|不知道是|记不清|搞不清|弄不清|都[删扔]|全部|所有") { return true }
    // A directly named object must match in full. A shared suffix alone cannot
    // turn a different object into the only possible match.
    if removing,
      let m = text.firstMatch(of: #/(?:删除|删掉|移除|撤回|忘掉|把|将)([\p{Han}A-Za-z0-9]{2,8})(?:那条|这条)/#)
    {
      // A temporal lead-in describes the mention, not the name of the object.
      let name = String(m.1).replacingOccurrences(
        of: "^(?:当初|先前|早先|以前|之前|刚才|原先|上次|那时|当时|前阵子)(?:提过|说过|提到)?的?",
        with: "", options: .regularExpression)
      if !name.isEmpty && !(chosen["text"] ?? "").contains(name) { return true }
    }
    let mentioned = pairs(text)
    let selected = mentioned.intersection(pairs(chosen["text"] ?? ""))
    if selected.isEmpty { return removing && pool.count > 1 }
    return pool.contains { other in
      other["id"] != chosen["id"] && selected.isSubset(of: pairs(other["text"] ?? ""))
    }
  }
}
