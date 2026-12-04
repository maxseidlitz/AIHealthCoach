import SwiftUI

struct OnboardingView: View {
    @ObservedObject var model: AppModel
    @State private var url = ""
    @State private var token = ""
    @State private var busy = false

    var body: some View {
        NavigationStack {
            Form {
                Section("Server") {
                    TextField("https://<tailscale-host>", text: $url)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    SecureField("INGEST_TOKEN", text: $token)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
                Section {
                    Button {
                        busy = true
                        Task {
                            await model.connect(urlString: url, token: token)
                            busy = false
                            if model.isConfigured { token = "" }
                        }
                    } label: {
                        Text(busy ? "Verbinde …" : "Verbinden und Health freigeben")
                    }
                    .disabled(busy || url.isEmpty || token.isEmpty)
                } footer: {
                    if let message = model.errorMessage {
                        Text(message).foregroundStyle(.red)
                    } else {
                        Text("Das Token wird im Schlüsselbund gespeichert. Health-Daten gehen nur an deinen eigenen Server.")
                    }
                }
            }
            .navigationTitle("Baseline Sync")
        }
    }
}
