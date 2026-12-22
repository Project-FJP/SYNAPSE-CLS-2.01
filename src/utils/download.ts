const BLOB_REVOKE_DELAY_MS = 1_000; // BOUND: lets Safari/WebKit start reading the blob URL before revocation

/**
 * Triggers a browser file download from an in-memory string payload and
 * releases the object URL after a short delay to avoid browser download races.
 */
export function downloadBlob(filename: string, content: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  // RATIONALE: Synchronous revoke can cancel downloads in WebKit before the file stream opens.
  window.setTimeout(() => URL.revokeObjectURL(url), BLOB_REVOKE_DELAY_MS);
}
