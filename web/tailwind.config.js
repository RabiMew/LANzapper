/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        oled: {
          bg: '#000000',
          surface: '#111114',
          elevated: '#18181B',
          card: '#0D0D10',
          accent: '#818CF8',
          online: '#34D399',
          warn: '#FBBF24',
          danger: '#FB7185',
        },
        lz: {
          bg: 'var(--lz-bg)',
          surface: 'var(--lz-surface)',
          elevated: 'var(--lz-elevated)',
          card: 'var(--lz-card)',
          pad: 'var(--lz-pad)',
          text: 'var(--lz-text)',
          secondary: 'var(--lz-text-secondary)',
          muted: 'var(--lz-text-muted)',
          accent: 'var(--lz-accent)',
        },
      },
      boxShadow: {
        'violet-glow': 'var(--lz-accent-glow)',
        'soft-ring': 'var(--lz-pad-ring)',
        'card-subtle': 'var(--lz-card-shadow)',
      },
      keyframes: {
        'pulse-ring': {
          '0%': { transform: 'scale(0.85)', opacity: '0.85' },
          '100%': { transform: 'scale(1.35)', opacity: '0' },
        },
        'sheet-up': {
          '0%': { transform: 'translateY(100%)' },
          '100%': { transform: 'translateY(0)' },
        },
        'fade-in': {
          '0%': { opacity: '0' },
          '100%': { opacity: '1' },
        },
      },
      animation: {
        'pulse-ring': 'pulse-ring 0.45s ease-out forwards',
        'sheet-up': 'sheet-up 0.24s cubic-bezier(0.16, 1, 0.3, 1) forwards',
        'fade-in': 'fade-in 0.18s ease-out forwards',
      },
    },
  },
  plugins: [],
};
