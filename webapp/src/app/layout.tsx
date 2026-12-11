"use client";

import React, { useEffect } from "react";
import { TonConnectUIProvider } from "@tonconnect/ui-react";
import { init, miniApp, hapticFeedback } from "@telegram-apps/sdk-react";

export default function RootLayout({ children }: { children: React.ReactNode }) {
  useEffect(() => {
    try {
      init();
      if (miniApp.mount.isAvailable()) {
        miniApp.mount();
      }
      if (hapticFeedback.impactOccurred.isAvailable()) {
        hapticFeedback.impactOccurred("light");
      }
    } catch {
      // Запуск вне Telegram
    }
  }, []);

  const manifestUrl =
    process.env.NEXT_PUBLIC_TONCONNECT_MANIFEST ||
    "https://example.com/tonconnect-manifest.json";

  return (
    <html lang="ru">
      <body style={{ margin: 0, fontFamily: "system-ui, sans-serif", background: "#0f172a", color: "#f8fafc" }}>
        <TonConnectUIProvider manifestUrl={manifestUrl}>
          {children}
        </TonConnectUIProvider>
      </body>
    </html>
  );
}
