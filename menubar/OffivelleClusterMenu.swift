// Offivelle Cluster menu-bar icon: shows your Macs, loaded models and running jobs, and opens the page.
// Reads http://127.0.0.1:7420/api/cluster every 10 seconds. Changes nothing by itself.
import AppKit
import SwiftUI

struct Cluster: Decodable { let nodes: [NodeEntry] }
struct NodeEntry: Decodable {
    let url: String?
    let reachable: Bool
    let node: Node?
    let jobs: [Job]?
    let engine: Engine?
}
struct Node: Decodable { let name: String }
struct Job: Decodable { let kind: String; let name: String; let status: String; let bytes_done: Int?; let bytes_total: Int? }
struct Engine: Decodable { let loaded: [String]? }

@MainActor
final class Status: ObservableObject {
    @Published var nodes: [NodeEntry] = []
    @Published var problem: String? = "Starting…"
    private var timer: Timer?

    init() {
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { _ in
            Task { @MainActor in self.refresh() }
        }
    }

    func refresh() {
        guard let url = URL(string: "http://127.0.0.1:7420/api/cluster") else { return }
        Task {
            do {
                let (data, _) = try await URLSession.shared.data(from: url)
                let cluster = try JSONDecoder().decode(Cluster.self, from: data)
                self.nodes = cluster.nodes
                self.problem = nil
            } catch {
                self.problem = "Offivelle Cluster is not running on this Mac"
            }
        }
    }

    var busy: Bool { nodes.contains { ($0.jobs ?? []).contains { $0.status == "running" } } }
}

/// The Offivelle Cluster robot, drawn black on clear so macOS tints it for light and dark menu bars.
enum Icons {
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
            if let problem = status.problem {
                Text(problem)
            }
            ForEach(Array(status.nodes.enumerated()), id: \.offset) { _, entry in
                let name = entry.node?.name ?? entry.url ?? "Mac"
                Text(entry.reachable ? "● \(name)" : "○ \(name) (not reachable)")
                ForEach(entry.engine?.loaded ?? [], id: \.self) { model in
                    Text("    in memory: \(model)")
                }
                ForEach(Array((entry.jobs ?? []).filter { $0.status == "running" }.enumerated()), id: \.offset) { _, job in
                    let pct = (job.bytes_total ?? 0) > 0 ? " \(100 * (job.bytes_done ?? 0) / max(job.bytes_total ?? 1, 1))%" : ""
                    Text("    \(job.kind): \(job.name)\(pct)")
                }
            }
            Divider()
            Button("Open Offivelle Cluster") {
                NSWorkspace.shared.open(URL(string: "http://127.0.0.1:7420")!)
            }
            Button("Refresh") { status.refresh() }
            Divider()
            Button("Quit menu-bar icon") { NSApplication.shared.terminate(nil) }
        } label: {
            if status.busy {
                Image(systemName: "arrow.triangle.2.circlepath")
            } else if let robot = Icons.menuBar {
                Image(nsImage: robot)
            } else {
                Image(systemName: "leaf")
            }
        }
    }
}
