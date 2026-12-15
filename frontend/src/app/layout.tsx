import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Providers } from "./providers";
import "./globals.css";

export const metadata: Metadata = {
  title: "CodeScope",
  description: "GitHub AI code review dashboard",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        {/* Set the theme before first paint so dark is the default everywhere. */}
        <script
          dangerouslySetInnerHTML={{
            __html:
              "try{var t=localStorage.getItem('codescope.theme');var d=t?t==='dark':window.matchMedia('(prefers-color-scheme: dark)').matches||true;if(d)document.documentElement.classList.add('dark');}catch(e){document.documentElement.classList.add('dark');}",
          }}
        />
      </head>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
