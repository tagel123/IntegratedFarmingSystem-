/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        brand: { 50: '#f1f8f1', 100: '#dcefdc', 500: '#2e7d32', 600: '#256b29', 700: '#1b5e20', 900: '#0f3a13' },
      },
    },
  },
  plugins: [],
}
