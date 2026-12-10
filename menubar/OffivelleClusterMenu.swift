// Offivelle Cluster menu-bar app: the one place to see and control Offivelle Cluster on this Mac.
// Start, stop and restart it; see your Macs and how they are linked; load and unload models;
// switch the models' tools; update this Mac. It talks to http://127.0.0.1:7420 and to launchd,
// so it works even when Offivelle Cluster itself is stopped.
import AppKit
import SwiftUI

// MARK: - What /api/cluster says (every field optional: a Mac on an older version may leave some out)

struct Cluster: Decodable { let nodes: [NodeEntry] }

struct NodeEntry: Decodable, Identifiable {
    let url: String?
    let reachable: Bool
    let error: String?
    let node: Node?
    let models: ModelList?
    let jobs: [Job]?
    let engine: Engine?
    var id: String { url ?? "this Mac" }
    var isThisMac: Bool { url == nil }
    var name: String { node?.name ?? url.map(Self.shortName) ?? "This Mac" }

    /// "http://Studio.local:7420" -> "Studio"
    static func shortName(_ url: String) -> String {
        let host = URL(string: url)?.host ?? url
        return host.replacingOccurrences(of: ".local", with: "")
    }

    /// Text models this Mac can load (what the chat can use).
    var loadable: [Model] {
        let all = (models?.stores ?? []).flatMap { $0.models ?? [] } + (models?.foreign ?? [])
        var seen = Set<String>()
        return all.filter { ($0.usable ?? false) && ($0.kind ?? "text") == "text" && seen.insert($0.name).inserted }
            .sorted { $0.name.lowercased() < $1.name.lowercased() }
    }
}

struct Node: Decodable { let name: String; let version: String?; let hardware: Hardware? }
struct Hardware: Decodable {
    let chip: String?
    let memory_bytes: Int64?
    let thunderbolt_ports: [Port]?
    let rdma: Rdma?
}
struct Port: Decodable { let connected: Bool?; let speed_gbps: Double?; let peer_name: String? }
struct Rdma: Decodable { let enabled: Bool?; let active_devices: [String]? }
struct ModelList: Decodable { let stores: [Store]?; let foreign: [Model]? }
struct Store: Decodable { let models: [Model]? }
struct Model: Decodable, Hashable { let name: String; let usable: Bool?; let kind: String?; let size_bytes: Int64? }
struct Job: Decodable { let kind: String; let name: String; let status: String; let bytes_done: Int64?; let bytes_total: Int64? }
struct Engine: Decodable { let loaded: [String]? }

struct LoadedRow: Identifiable { let mac: NodeEntry; let model: String; var id: String { mac.id + "/" + model } }
struct JobRow: Identifiable { let mac: NodeEntry; let job: Job; var id: String { mac.id + "/" + job.kind + "/" + job.name } }

// MARK: - The background service, through launchd (so Start works when nothing answers)

enum Service {
    static let label = "com.offivelle.cluster"
    static var domain: String { "gui/\(getuid())" }
    static var plist: URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/LaunchAgents/\(label).plist")
    }
    static var installed: Bool { FileManager.default.fileExists(atPath: plist.path) }
    static var loaded: Bool { run("/bin/launchctl", ["print", "\(domain)/\(label)"]) == 0 }

    static func start() {
        if loaded { run("/bin/launchctl", ["kickstart", "\(domain)/\(label)"]) }
        else { run("/bin/launchctl", ["bootstrap", domain, plist.path]) }
    }
    /// Stays stopped until Start, or until the next login.
    static func stop() { run("/bin/launchctl", ["bootout", "\(domain)/\(label)"]) }
    static func restart() {
        if loaded { run("/bin/launchctl", ["kickstart", "-k", "\(domain)/\(label)"]) } else { start() }
    }

    /// Where the service writes its log, as its launchd file says.
    static var log: URL? {
        guard let data = try? Data(contentsOf: plist),
              let dict = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              let path = dict["StandardOutPath"] as? String else { return nil }
        return URL(fileURLWithPath: path)
    }
}

@discardableResult
func run(_ path: String, _ args: [String], output: URL? = nil) -> Int32 {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: path)
    process.arguments = args
    if let output {
        try? FileManager.default.createDirectory(at: output.deletingLastPathComponent(), withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: output.path, contents: nil)
        let handle = try? FileHandle(forWritingTo: output)
        process.standardOutput = handle
        process.standardError = handle
    } else {
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
    }
    do { try process.run() } catch { return -1 }
    process.waitUntilExit()
    return process.terminationStatus
}

/// "0.0.10" > "0.0.9"
func newer(_ a: String, than b: String) -> Bool {
    let x = a.split(separator: ".").map { Int($0) ?? 0 }, y = b.split(separator: ".").map { Int($0) ?? 0 }
    for i in 0..<max(x.count, y.count) {
        let p = i < x.count ? x[i] : 0, q = i < y.count ? y[i] : 0
        if p != q { return p > q }
    }
    return false
}

// MARK: - State

enum RunState: Equatable {
    case running, starting, stopping, stopped, notAnswering, notInstalled

    var words: String {
        switch self {
        case .running: return "Running"
        case .starting: return "Starting…"
        case .stopping: return "Stopping…"
        case .stopped: return "Stopped"
        case .notAnswering: return "Not answering"
        case .notInstalled: return "Not set up on this Mac"
        }
    }
}

let toolSwitches: [(key: String, label: String)] = [
    ("web", "Web search and pages"), ("documents", "Your documents"), ("python", "Run Python"),
    ("mcp", "Connectors"), ("memory", "Memory across chats"), ("browser", "Real browser and site crawl"),
    ("files", "Read any file"), ("video", "Video transcripts"), ("code", "Read a code project"),
]

@MainActor
final class Status: ObservableObject {
    @Published var state: RunState = .starting
    @Published var nodes: [NodeEntry] = []
    @Published var tools: [String: Bool] = [:]
    @Published var busy: Set<String> = []          // models being loaded or unloaded
    @Published var message: String?
    @Published var latest: String?                  // newest release on offivelle.com
    @Published var updating = false
    @Published var canUpdateItself = false          // the service installs releases by itself (0.0.5 and later)
    @Published var autoUpdate = true                // ... and does so at a quiet moment, unless switched off
    @Published var updateNote: String?              // why the last automatic update did not happen
    @Published var measuring: Set<String> = []      // Macs whose cable is being measured
    @Published var linkResults: [String: (speed: String, advice: String?)] = [:]
    private var pending: (RunState, Date)?         // Start or Stop pressed: show it until it happens
    private var timer: Timer?
    static let base = "http://127.0.0.1:7420"
    static let updateLog = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Logs/Offivelle Cluster/update.log")

    init() {
        refresh()
        checkLatest()
        timer = Timer.scheduledTimer(withTimeInterval: 6, repeats: true) { _ in
            Task { @MainActor in self.refresh() }
        }
        Timer.scheduledTimer(withTimeInterval: 6 * 3600, repeats: true) { _ in
            Task { @MainActor in self.checkLatest() }
        }
    }

    var thisMac: NodeEntry? { nodes.first { $0.isThisMac } }
    var version: String? { thisMac?.node?.version }
    var linkedMacs: Int { nodes.filter { !$0.isThisMac && $0.reachable }.count }
    var anyJob: Bool { nodes.contains { ($0.jobs ?? []).contains { $0.status == "running" } } || !busy.isEmpty }

    func refresh() {
        Task {
            do {
                let data = try await Self.get("/api/cluster")
                let cluster = try JSONDecoder().decode(Cluster.self, from: data)
                nodes = cluster.nodes
                if pending?.0 != .stopping { state = .running; pending = nil }  // still answering while it stops
                if let raw = try? await Self.get("/api/tools"),
                   let dict = try? JSONSerialization.jsonObject(with: raw) as? [String: Any] {
                    tools = dict.compactMapValues { $0 as? Bool }
                }
                readUpdate(try? await Self.get("/api/update"))
            } catch {
                let installed = Service.installed
                let loaded = installed ? await Task.detached { Service.loaded }.value : false
                if let wanted = pending, Date().timeIntervalSince(wanted.1) < 90, loaded {
                    state = wanted.0  // launchd has it but it is not answering yet (or not gone yet)
                } else {
                    pending = nil
                    state = !installed ? .notInstalled : (loaded ? .notAnswering : .stopped)
                }
                nodes = []
            }
        }
    }

    func control(_ action: @escaping @Sendable () -> Void, showing: RunState) {
        pending = (showing, Date())
        state = showing
        message = nil
        Task {
            await Task.detached { action() }.value
            try? await Task.sleep(nanoseconds: 1_500_000_000)
            refresh()
        }
    }

    func load(_ model: String, on mac: NodeEntry) {
        busy.insert(model)
        message = "Loading \(model) on \(mac.name)… the first time can take a minute."
        Task {
            var body: [String: Any] = ["name": model]
            if let url = mac.url { body["node"] = url }
            let (code, data) = await Self.post("/api/load", body, timeout: 600)
            busy.remove(model)
            message = code == 200 ? "\(model) is ready on \(mac.name)." : Self.problem(data, or: "\(model) could not be loaded")
            refresh()
        }
    }

    func unload(_ model: String, on mac: NodeEntry) {
        busy.insert(model)
        Task {
            var body: [String: Any] = ["name": model]
            if let url = mac.url { body["node"] = url }
            let (code, data) = await Self.post("/api/unload", body, timeout: 60)
            busy.remove(model)
            message = code == 200 ? "\(model) is out of memory on \(mac.name)." : Self.problem(data, or: "\(model) could not be unloaded")
            refresh()
        }
    }

    func setTool(_ key: String, _ on: Bool) {
        tools[key] = on
        Task {
            let (code, data) = await Self.post("/api/tools", [key: on], timeout: 20)
            if code != 200 { message = Self.problem(data, or: "that setting could not be changed") }
            refresh()
        }
    }

    /// What the service says about updates. An older service has no /api/update: the menu then updates
    /// with the one-line installer, as before.
    func readUpdate(_ raw: Data?) {
        guard let raw, let dict = try? JSONSerialization.jsonObject(with: raw) as? [String: Any] else {
            canUpdateItself = false
            return
        }
        canUpdateItself = dict["can"] as? Bool ?? false
        autoUpdate = dict["auto"] as? Bool ?? true
        if let found = dict["latest"] as? String, latest.map({ newer(found, than: $0) }) ?? true { latest = found }
        let state = dict["state"] as? String
        if canUpdateItself { updating = state == "updating" || state == "checking" }
        updateNote = state == "failed" || state == "waiting" ? dict["message"] as? String : nil
    }

    func setAutoUpdate(_ on: Bool) {
        autoUpdate = on
        Task {
            let (code, data) = await Self.post("/api/update", ["auto": on], timeout: 20)
            if code != 200 { message = Self.problem(data, or: "that setting could not be changed") }
            refresh()
        }
    }

    /// How fast the cable to that Mac is: one stream, four at once, and what would make it faster.
    func measureLink(to mac: NodeEntry) {
        guard let url = mac.url else { return }
        measuring.insert(url)
        Task {
            let (code, data) = await Self.post("/api/link/measure", ["node": url], timeout: 180)
            measuring.remove(url)
            let dict = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
            guard code == 200 else {
                linkResults[url] = (Self.problem(data, or: "The link could not be measured"), nil)
                return
            }
            var speed: [String] = []
            if let one = dict["one_stream_gbps"] as? Double, let four = dict["four_streams_gbps"] as? Double {
                speed.append(String(format: "%.1f Gbit/s, %.1f with four streams", one, four))
            }
            if let ping = dict["ping_ms"] as? [String: Any], let avg = ping["avg"] as? Double {
                speed.append(String(format: "%.2f ms", avg))
            }
            if let mtu = dict["mtu"] as? Int { speed.append("MTU \(mtu)") }
            let advice = ((dict["advice"] as? [String]) ?? []).first ?? dict["note"] as? String
            linkResults[url] = (speed.isEmpty ? "Measured." : speed.joined(separator: " · "), advice)
        }
    }

    func checkLatest() {
        Task {
            guard let url = URL(string: "https://offivelle.com/cluster/latest.txt"),
                  let (data, _) = try? await URLSession.shared.data(from: url),
                  let text = String(data: data, encoding: .utf8),
                  let wheel = text.split(whereSeparator: \.isWhitespace).first,
                  wheel.hasPrefix("offivelle_cluster-") else { return }
            latest = wheel.dropFirst("offivelle_cluster-".count).split(separator: "-").first.map(String.init)
        }
    }

    /// The service fetches the signed release and restarts into it; this menu is replaced and reopens.
    /// An older service cannot do that: then the same one line as on offivelle.com.
    func updateThisMac() {
        updating = true
        if canUpdateItself {
            message = "Updating this Mac: Offivelle Cluster restarts in about a minute."
            Task {
                let (_, data) = await Self.post("/api/update/now", [:], timeout: 300)
                let dict = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
                switch dict?["state"] as? String {
                case "updating": message = dict?["message"] as? String ?? message
                case "current": updating = false; message = "This Mac already has the newest version."
                default:
                    updating = false
                    message = (dict?["message"] as? String).map { "The update did not start: \($0)" } ?? "The update did not start."
                }
            }
            return
        }
        message = "Updating this Mac. It takes a few minutes; this menu restarts when it is done."
        let log = Self.updateLog
        Task.detached {
            let code = run("/bin/sh", ["-c", "curl -fsSL https://offivelle.com/cluster/install.sh | sh"], output: log)
            await MainActor.run {
                self.updating = false
                self.message = code == 0 ? "Updated." : "The update stopped. Show update log, below, says why."
                self.refresh()
            }
        }
    }

    static func get(_ path: String) async throws -> Data {
        var request = URLRequest(url: URL(string: base + path)!)
        request.timeoutInterval = 8
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return data
    }

    static func post(_ path: String, _ body: [String: Any], timeout: TimeInterval) async -> (Int, Data) {
        var request = URLRequest(url: URL(string: base + path)!)
        request.httpMethod = "POST"
        request.timeoutInterval = timeout
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        guard let (data, response) = try? await URLSession.shared.data(for: request) else { return (0, Data()) }
        return ((response as? HTTPURLResponse)?.statusCode ?? 0, data)
    }

    static func problem(_ data: Data, or fallback: String) -> String {
        let dict = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        return ((dict?["error"] as? String) ?? (dict?["detail"] as? String)).map { "\(fallback): \($0)" } ?? "\(fallback)."
    }
}

// MARK: - Look: the logo's slate night and gold

extension Color {
    static let night = Color(red: 0x11 / 255, green: 0x13 / 255, blue: 0x18 / 255)
    static let raised = Color(red: 0x22 / 255, green: 0x26 / 255, blue: 0x31 / 255)
    static let line = Color(red: 0x2F / 255, green: 0x34 / 255, blue: 0x41 / 255)
    static let cream = Color(red: 0xF1 / 255, green: 0xEC / 255, blue: 0xE3 / 255)
    static let muted = Color(red: 0x9C / 255, green: 0xA1 / 255, blue: 0xAC / 255)
    static let gold = Color(red: 0xF2 / 255, green: 0xBD / 255, blue: 0x57 / 255)
    static let goldInk = Color(red: 0x1A / 255, green: 0x1D / 255, blue: 0x24 / 255)
    static let sage = Color(red: 0x7C / 255, green: 0xC5 / 255, blue: 0x9A / 255)
    static let ember = Color(red: 0xEE / 255, green: 0x91 / 255, blue: 0x50 / 255)
    static let rose = Color(red: 0xEB / 255, green: 0x84 / 255, blue: 0x7C / 255)
}

struct Gold: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 12, weight: .semibold)).foregroundStyle(Color.goldInk)
            .padding(.horizontal, 10).padding(.vertical, 4)
            .background(Color.gold.opacity(configuration.isPressed ? 0.8 : 1), in: RoundedRectangle(cornerRadius: 6))
    }
}

struct Quiet: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 12)).foregroundStyle(Color.cream)
            .padding(.horizontal, 10).padding(.vertical, 4)
            .background(Color.raised.opacity(configuration.isPressed ? 0.6 : 1), in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.line))
    }
}

struct Heading: View {
    let text: String
    var body: some View {
        Text(text.uppercased()).font(.system(size: 10.5, weight: .semibold)).foregroundStyle(Color.muted).kerning(0.6)
    }
}

struct Dot: View {
    let color: Color
    var body: some View { Circle().fill(color).frame(width: 8, height: 8) }
}

// MARK: - The panel

struct Panel: View {
    @ObservedObject var status: Status

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            header
            if status.state == .running {
                macs
                models
                settings
            } else if status.state == .notInstalled {
                notInstalled
            }
            if let message = status.message {
                Text(message).font(.system(size: 11.5)).foregroundStyle(Color.muted).fixedSize(horizontal: false, vertical: true)
            }
            footer
        }
        .padding(16)
        .frame(width: 360)
        .background(Color.night)
        .foregroundStyle(Color.cream)
        .environment(\.colorScheme, .dark)
        .onAppear { status.refresh() }
    }

    var stateColor: Color {
        switch status.state {
        case .running: return .sage
        case .starting, .stopping: return .ember
        case .stopped, .notInstalled: return .muted
        case .notAnswering: return .rose
        }
    }

    var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Image(nsImage: NSApplication.shared.applicationIconImage).resizable().frame(width: 30, height: 30)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Offivelle Cluster").font(.system(size: 15, weight: .semibold, design: .serif))
                    HStack(spacing: 6) {
                        Dot(color: stateColor)
                        Text(status.state.words + (status.state == .running && status.linkedMacs > 0
                             ? " · \(status.linkedMacs + 1) Macs linked" : ""))
                            .font(.system(size: 12)).foregroundStyle(Color.muted)
                        if let version = status.version {
                            Text(version).font(.system(size: 11, design: .monospaced)).foregroundStyle(Color.muted)
                        }
                    }
                }
                Spacer()
            }
            HStack(spacing: 6) {
                switch status.state {
                case .running, .notAnswering:
                    Button("Stop") { status.control({ Service.stop() }, showing: .stopping) }.buttonStyle(Quiet())
                    Button("Restart") { status.control({ Service.restart() }, showing: .starting) }.buttonStyle(Quiet())
                case .stopped:
                    Button("Start") { status.control({ Service.start() }, showing: .starting) }.buttonStyle(Gold())
                case .starting, .stopping:
                    ProgressView().controlSize(.small)
                case .notInstalled:
                    EmptyView()
                }
                Spacer()
                if status.updating && status.canUpdateItself {
                    ProgressView().controlSize(.small)
                } else if let latest = status.latest, let version = status.version, newer(latest, than: version) {
                    if status.updating {
                        ProgressView().controlSize(.small)
                    } else {
                        Button("Update to \(latest)") { status.updateThisMac() }.buttonStyle(Gold())
                    }
                }
            }
        }
    }

    var macs: some View {
        VStack(alignment: .leading, spacing: 8) {
            Heading(text: "Macs")
            ForEach(status.nodes) { mac in
                HStack(alignment: .top, spacing: 8) {
                    Dot(color: mac.reachable ? .sage : .rose).padding(.top, 4)
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Text(mac.name).font(.system(size: 13, weight: .medium))
                            if mac.isThisMac { Text("this Mac").font(.system(size: 10.5)).foregroundStyle(Color.muted) }
                        }
                        Text(detail(mac)).font(.system(size: 11.5)).foregroundStyle(mac.reachable ? Color.muted : Color.rose)
                        if let older = olderNote(mac) {
                            Text(older).font(.system(size: 11.5)).foregroundStyle(Color.ember)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        if let url = mac.url, let result = status.linkResults[url] {
                            Text(result.speed).font(.system(size: 11.5)).foregroundStyle(Color.cream)
                            if let advice = result.advice {
                                Text(advice).font(.system(size: 11)).foregroundStyle(Color.ember)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                    Spacer()
                    if let url = mac.url, mac.reachable {
                        if status.measuring.contains(url) {
                            ProgressView().controlSize(.small)
                        } else {
                            Button("Measure link") { status.measureLink(to: mac) }.buttonStyle(Quiet())
                        }
                    }
                }
            }
        }
    }

    func detail(_ mac: NodeEntry) -> String {
        guard mac.reachable else { return "Not reachable. Is it on, with Offivelle Cluster running?" }
        var parts: [String] = []
        if let chip = mac.node?.hardware?.chip { parts.append(chip) }
        if let bytes = mac.node?.hardware?.memory_bytes { parts.append("\(bytes / 1_073_741_824) GB") }
        if let port = mac.node?.hardware?.thunderbolt_ports?.first(where: { $0.connected ?? false }) {
            let speed = port.speed_gbps.map { " \(Int($0)) Gb/s" } ?? ""
            let fast = (mac.node?.hardware?.rdma?.active_devices ?? []).isEmpty ? "" : ", fast link on"
            parts.append("Thunderbolt\(speed)\(fast)")
        }
        return parts.joined(separator: " · ")
    }

    func olderNote(_ mac: NodeEntry) -> String? {
        guard !mac.isThisMac, let theirs = mac.node?.version, let mine = status.version, newer(mine, than: theirs) else { return nil }
        return "Version \(theirs), older than this Mac. On that Mac, click Update in this menu, or run the install line again."
    }

    var models: some View {
        VStack(alignment: .leading, spacing: 8) {
            Heading(text: "Models in memory")
            let loaded = status.nodes.flatMap { mac in (mac.engine?.loaded ?? []).map { LoadedRow(mac: mac, model: $0) } }
            if loaded.isEmpty {
                Text("None. A model loads when you chat, or load one here.").font(.system(size: 11.5)).foregroundStyle(Color.muted)
            }
            ForEach(loaded) { row in
                let mac = row.mac, model = row.model
                HStack {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(model).font(.system(size: 12.5)).lineLimit(1).truncationMode(.middle)
                        Text(mac.name).font(.system(size: 11)).foregroundStyle(Color.muted)
                    }
                    Spacer()
                    if status.busy.contains(model) { ProgressView().controlSize(.small) }
                    else { Button("Unload") { status.unload(model, on: mac) }.buttonStyle(Quiet()) }
                }
            }
            ForEach(status.nodes.flatMap { mac in (mac.jobs ?? []).filter { $0.status == "running" }.map { JobRow(mac: mac, job: $0) } }) { row in
                let mac = row.mac, job = row.job
                VStack(alignment: .leading, spacing: 3) {
                    Text("\(job.kind.capitalized): \(job.name) on \(mac.name)").font(.system(size: 11.5)).lineLimit(1)
                    if let total = job.bytes_total, total > 0 {
                        ProgressView(value: Double(job.bytes_done ?? 0), total: Double(total)).tint(.gold)
                    } else {
                        ProgressView().progressViewStyle(.linear).tint(.gold)
                    }
                }
            }
            Menu("Load a model…") {
                ForEach(status.nodes.filter { $0.reachable }) { mac in
                    Section(mac.name) {
                        let models = mac.loadable
                        if models.isEmpty { Text("No chat models on this Mac yet") }
                        ForEach(models, id: \.name) { model in
                            Button(model.name) { status.load(model.name, on: mac) }
                        }
                    }
                }
            }
            .menuStyle(.button).buttonStyle(.borderless).fixedSize().foregroundStyle(Color.gold)
        }
    }

    var settings: some View {
        VStack(alignment: .leading, spacing: 6) {
            Heading(text: "What models may use")
            LazyVGrid(columns: [GridItem(.flexible(), alignment: .leading), GridItem(.flexible(), alignment: .leading)], spacing: 4) {
                ForEach(toolSwitches, id: \.key) { tool in
                    Toggle(tool.label, isOn: Binding(get: { status.tools[tool.key] ?? false },
                                                     set: { status.setTool(tool.key, $0) }))
                        .toggleStyle(.checkbox).font(.system(size: 11.5)).tint(.gold)
                }
            }
            if status.canUpdateItself {
                Toggle("Install new versions by itself, when no model is busy",
                       isOn: Binding(get: { status.autoUpdate }, set: { status.setAutoUpdate($0) }))
                    .toggleStyle(.checkbox).font(.system(size: 11.5)).tint(.gold).padding(.top, 4)
                if let note = status.updateNote {
                    Text(note).font(.system(size: 11)).foregroundStyle(Color.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    var notInstalled: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Offivelle Cluster is not set up on this Mac yet. In Terminal, run:").font(.system(size: 12))
            let line = "curl -fsSL https://offivelle.com/cluster/install.sh | sh"
            HStack {
                Text(line).font(.system(size: 11, design: .monospaced)).textSelection(.enabled)
                Button("Copy") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(line, forType: .string)
                }.buttonStyle(Quiet())
            }
        }
    }

    var footer: some View {
        VStack(alignment: .leading, spacing: 8) {
            Divider().overlay(Color.line)
            HStack(spacing: 6) {
                Button("Open Offivelle Cluster") { open("") }.buttonStyle(Gold()).disabled(status.state != .running)
                Button("All settings") { open("#/settings") }.buttonStyle(Quiet()).disabled(status.state != .running)
                Spacer()
            }
            HStack(spacing: 6) {
                Button("Show log") {
                    if let log = Service.log { NSWorkspace.shared.open(log) }
                }.buttonStyle(Quiet())
                if FileManager.default.fileExists(atPath: Status.updateLog.path) {
                    Button("Show update log") { NSWorkspace.shared.open(Status.updateLog) }.buttonStyle(Quiet())
                }
                Spacer()
                Button("Quit menu") { NSApplication.shared.terminate(nil) }.buttonStyle(Quiet())
            }
        }
    }

    func open(_ fragment: String) {
        NSWorkspace.shared.open(URL(string: Status.base + "/" + fragment)!)
    }
}

// MARK: - The robot in the menu bar

enum Icons {
    /// Drawn black on clear so macOS tints it for light and dark menu bars.
    static let menuBar: NSImage? = {
        guard let image = Bundle.main.image(forResource: "menubarTemplate") else { return nil }
        image.isTemplate = true
        // 18 points tall whatever the file says about its resolution (a 600 dpi file showed as a dot).
        if image.size.height > 0 {
            image.size = NSSize(width: 18 * image.size.width / image.size.height, height: 18)
        }
        return image
    }()
}

@main
struct OffivelleClusterMenu: App {
    @StateObject private var status = Status()

    var body: some Scene {
        MenuBarExtra {
            Panel(status: status)
        } label: {
            if status.anyJob {
                Image(systemName: "arrow.triangle.2.circlepath")
            } else if let robot = Icons.menuBar {
                // Dimmed when Offivelle Cluster is not running, so a glance says it.
                Image(nsImage: robot).opacity(status.state == .running ? 1 : 0.45)
            } else {
                Image(systemName: "cpu")
            }
        }
        .menuBarExtraStyle(.window)
    }
}
