import '@fontsource-variable/plus-jakarta-sans';
import '@fontsource-variable/jetbrains-mono';
import {createRoot} from 'react-dom/client';
import App from './App.tsx';
import './index.css';
import {installDesktopHabits} from './adapters/desktopHabits';

installDesktopHabits();

createRoot(document.getElementById('root')!).render(<App />);
