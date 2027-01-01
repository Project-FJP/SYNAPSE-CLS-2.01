import '@fontsource-variable/plus-jakarta-sans';
import '@fontsource-variable/jetbrains-mono';
import {createRoot} from 'react-dom/client';
import App from './App.tsx';
import './index.css';
import {installDesktopHabits} from './adapters/desktopHabits';
import {installMotionAttribute} from './adapters/motionPreference';
import {installWindowVisibility} from './adapters/windowVisibility';
import {MotionPrefsProvider} from './components/MotionPrefs';

installDesktopHabits();
// Vor dem ersten Bild: reduzierte Bewegung und verborgenes Fenster gelten schon fürs Einblenden.
installMotionAttribute();
installWindowVisibility();

createRoot(document.getElementById('root')!).render(
  <MotionPrefsProvider>
    <App />
  </MotionPrefsProvider>
);
