import { Component, type ErrorInfo, type ReactNode } from 'react';
import { AlertTriangle, RotateCcw } from 'lucide-react';

interface PanelErrorBoundaryProps {
  /** Name des Bereichs für die Meldung, z. B. „Hauptfenster“. */
  area: string;
  children: ReactNode;
}

interface PanelErrorBoundaryState {
  error: Error | null;
}

/**
 * Ein Fehler beim Zeichnen eines Bereichs legt nur diesen Bereich still. Ohne diese Grenze hängt React die ganze
 * Oberfläche aus, und im eigenen Fenster bliebe eine leere Fläche ohne jeden Hinweis.
 */
export class PanelErrorBoundary extends Component<PanelErrorBoundaryProps, PanelErrorBoundaryState> {
  state: PanelErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): PanelErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error(`Bereich „${this.props.area}“ konnte nicht gezeichnet werden`, error, info.componentStack);
  }

  render(): ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div
        role="alert"
        className="m-4 flex flex-col gap-3 rounded-lg border border-quarantined bg-quarantined-container p-4 text-on-quarantined-container"
      >
        <div className="flex items-center gap-2 text-title">
          <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{this.props.area} konnte nicht angezeigt werden</span>
        </div>
        <p className="select-text break-words font-mono text-label">{error.message || String(error)}</p>
        <p className="text-label">Die übrigen Bereiche laufen weiter. Die Details stehen in der Konsole.</p>
        <div>
          <button
            type="button"
            onClick={() => this.setState({ error: null })}
            className="inline-flex items-center gap-2 rounded-md border border-on-quarantined-container px-3 py-1 text-label font-medium hover:bg-quarantined hover:text-on-quarantined"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Erneut versuchen
          </button>
        </div>
      </div>
    );
  }
}
