/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        surface: {
          0: '#0a0a0b',
          1: '#111114',
          2: '#18181d',
          3: '#222228',
        },
        border: {
          subtle: '#2a2a33',
          DEFAULT: '#33333d',
          strong: '#44444f',
        },
        tx: {
          primary: '#f0f0f3',
          secondary: '#9090a0',
          muted: '#5a5a6a',
        },
        brand: {
          DEFAULT: '#6366f1',
          dim: '#4f51c5',
          muted: '#1e1f47',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'sans-serif'],
        mono: ['"JetBrains Mono"', '"Fira Code"', 'monospace'],
      },
      animation: {
        'pulse-slow': 'pulse 2.5s cubic-bezier(0.4,0,0.6,1) infinite',
        'fade-in': 'fadeIn 0.15s ease-out',
        'slide-up': 'slideUp 0.2s ease-out',
      },
      keyframes: {
        fadeIn:  { from: { opacity: '0' }, to: { opacity: '1' } },
        slideUp: { from: { opacity: '0', transform: 'translateY(6px)' }, to: { opacity: '1', transform: 'translateY(0)' } },
      },
    },
  },
  plugins: [],
}
