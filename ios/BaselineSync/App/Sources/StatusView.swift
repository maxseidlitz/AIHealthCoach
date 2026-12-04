import BaselineCore
import SwiftUI

struct StatusView: View {
    @ObservedObject var model: AppModel
    @State private var confirmReset = false

    var body: some View {
        NavigationStack {
            List {
                Section("Letzter Sync") {
                    ForEach(SyncStream.allCases, id: \.rawValue) { stream in
                        row(stream)
                    }
                }
                Section {
                    Button(model.isSyncing ? "Synchronisiere …" : "Jetzt synchronisieren") {
                        Task { await model.syncNow() }
                    }
                    .disabled(model.isSyncing)
                    Button("Verbindung zurücksetzen", role: .destructive) { confirmReset = true }
                }
            }
            .navigationTitle("Baseline Sync")
            .confirmationDialog("Server-Daten und Sync-Stand löschen?", isPresented: $confirmReset) {
                Button("Zurücksetzen", role: .destructive) { model.reset() }
            }
        }
    }

    @ViewBuilder
    private func row(_ stream: SyncStream) -> some View {
        let entry = model.status.streams[stream.rawValue]
        VStack(alignment: .leading, spacing: 2) {
            Text(stream.title)
            if let date = entry?.lastSuccess {
                Text("Zuletzt \(date, style: .relative) her").font(.footnote).foregroundStyle(.secondary)
            } else {
                Text("Noch nicht synchronisiert").font(.footnote).foregroundStyle(.secondary)
            }
            if let failure = entry?.lastFailure {
                Text(Self.text(for: failure)).font(.footnote).foregroundStyle(.red)
            }
        }
    }

    private static func text(for failure: SyncFailure) -> String {
        switch failure {
        case .network: return "Server nicht erreichbar – neuer Versuch folgt."
        case .server: return "Serverfehler – neuer Versuch folgt."
        case .unauthorized: return "Token abgelehnt – bitte Verbindung neu einrichten."
        case .rejected: return "Server hat die Daten abgelehnt."
        case .healthKit: return "Health-Zugriff fehlgeschlagen – Berechtigungen prüfen."
        case .notConfigured: return "Nicht eingerichtet."
        case .internalError: return "Interner Fehler – Daten konnten nicht verarbeitet werden."
        }
    }
}
