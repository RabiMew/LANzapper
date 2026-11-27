/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        oled: {
          bg: '#000000',
          surface: '#121212',
          elevated: '#18181B',
          card: '#0D0D10',
          accent: '#818CF8',
          online: '#34D399',
          warn: '#FBBF24',
          danger: '#FB7185',
        },
      },
      boxShadow: {
        'violet-glow': '0 0 28px -4px rgba(129, 140, 248, 0.35)',
        'soft-ring': 'inset 0 1px 0 0 rgba(255, 255, 255, 0.06)',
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
