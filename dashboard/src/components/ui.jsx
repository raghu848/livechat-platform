import { createContext, useCallback, useContext } from "react";

export const ErrorContext = createContext(() => {});

// Returns run(action): runs it and shows its error message, if any, at the top of the page.
export function useRun() {
  const setError = useContext(ErrorContext);
  return useCallback(async (action) => {
    setError("");
    try {
      return await action();
    } catch (e) {
      setError(e.message);
      window.scrollTo?.(0, 0);
      return undefined;
    }
  }, [setError]);
}

export const Row = ({ label, children }) => <label className="row">{label}{children}</label>;

export const Check = ({ label, checked, onChange }) => (
  <label className="row">
    <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {label}
  </label>
);
