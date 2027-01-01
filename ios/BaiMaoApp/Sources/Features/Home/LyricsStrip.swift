import SwiftUI
import BaiMaoCore

/// 歌词条：仅在 playing/paused 且有歌词时显示，按 position_sec 实时同步当前句与下一句。
struct LyricsStrip: View {
    let playback: PlaybackSnapshot

    var body: some View {
        if let view = syncedView, !view.current.isEmpty {
            VStack(spacing: 2) {
                Text("🎵 \(view.header)")
                    .font(.system(size: 11))
                    .foregroundStyle(Theme.inkMuted)
                    .lineLimit(1)
                Text(view.current)
                    .font(.system(size: 15, weight: .bold))
                    .foregroundStyle(Theme.ink)
                    .multilineTextAlignment(.center)
                    .lineLimit(2)
                if !view.next.isEmpty {
                    Text(view.next)
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.inkMuted)
                        .multilineTextAlignment(.center)
                        .lineLimit(1)
                }
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .frame(maxWidth: 420)
            .background(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .fill(Color.white.opacity(0.78))
                    .allowsHitTesting(false)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 16, style: .continuous)
                    .stroke(Theme.accent.opacity(0.16), lineWidth: 1)
                    .allowsHitTesting(false)
            )
            .shadow(color: Theme.ink.opacity(0.05), radius: 7, y: 4)
            .allowsHitTesting(false)
        }
    }

    private var syncedView: SyncedLyricView? {
        guard playback.status == "playing" || playback.status == "paused" else { return nil }
        return LyricsParser.syncedView(track: playback.currentTrack, positionSec: playback.positionSec)
    }
}
