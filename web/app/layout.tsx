import type { Metadata, Viewport } from "next";

import "./globals.css";
import { Providers } from "./providers";

export const metadata: Metadata = {
  title: "UK Liveability Index",
  description:
    "Explore the UK's and Ireland's neighbourhoods with open data and an AI assistant.",
};

export const viewport: Viewport = { width: "device-width", initialScale: 1 };

// Same logic as components/ThemeProvider.tsx, run before the first paint so a saved
// theme never flashes the other one. Keep the two in step.
const THEME_SCRIPT = `(function(){try{var t=localStorage.getItem("lix.theme"),r=document.documentElement;if(t==="light"||t==="dark")r.dataset.theme=t;else t="system";r.classList.toggle("dark",t==="dark"||(t==="system"&&matchMedia("(prefers-color-scheme: dark)").matches))}catch(e){}})();`;
// Same detection as components/LocaleProvider.tsx (lib/i18n.ts): the language of a shared
// link, else the stored choice, else the first browser language with a catalogue. Keep the list in step with MESSAGES.
const LOCALE_SCRIPT = `(function(){try{var has={en:"en-GB",cy:"cy-GB",gd:"gd-GB",ga:"ga-IE"},ok=function(x){return typeof has[x]==="string"},l;try{l=JSON.parse(decodeURIComponent(location.hash.slice(1))).g}catch(e){}if(!ok(l))l=localStorage.getItem("lix.locale");if(!ok(l)){l="en";var ls=navigator.languages||[navigator.language];for(var i=0;i<ls.length;i++){var b=(ls[i]||"").toLowerCase().split("-")[0];if(ok(b)){l=b;break}}}document.documentElement.lang=has[l]}catch(e){}})();`;

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en-GB" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
        <script dangerouslySetInnerHTML={{ __html: LOCALE_SCRIPT }} />
      </head>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
