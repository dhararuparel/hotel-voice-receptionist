import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        ivory: "#f8f5ef",
        sand: "#ece4d6",
        stone: "#d8ccb8",
        brass: "#a8834b",
        "brass-dark": "#8d6c3a",
        charcoal: "#1c2326",
        slate: "#4f5a5f",
      },
      fontFamily: {
        serif: ["var(--font-cormorant)", "Georgia", "Times New Roman", "serif"],
        sans: ["var(--font-inter)", "system-ui", "-apple-system", "sans-serif"],
      },
    },
  },
  plugins: [],
};

export default config;
