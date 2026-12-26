import { useLocation, useNavigate } from 'react-router';
import { useTransitionFocus } from '../../app/transitionFocus';
import LoginPage from './LoginPage';

const HOME = '/app';

/** The requested page if it is on this origin, rebuilt from its parsed parts; otherwise the home page. */
function returnTarget(from: unknown): string {
  if (typeof from !== 'string') return HOME;
  let url: URL;
  try {
    url = new URL(from, window.location.origin); // URL.canParse is newer than the supported browsers
  } catch {
    return HOME;
  }
  // A path that starts with two slashes would be read as another host when used again.
  if (url.origin !== window.location.origin || url.pathname.startsWith('//')) return HOME;
  return url.pathname + url.search + url.hash;
}

/** Product login: once the server session is active, open the page that was requested. */
export default function LoginRoute() {
  const navigate = useNavigate();
  const headingRef = useTransitionFocus();
  const state = useLocation().state as { from?: unknown } | null;
  return (
    <LoginPage
      headingRef={headingRef}
      onSuccess={() => void navigate(returnTarget(state?.from), { replace: true })}
    />
  );
}
