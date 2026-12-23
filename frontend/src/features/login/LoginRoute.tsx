import { useLocation, useNavigate } from 'react-router';
import LoginPage from './LoginPage';

const HOME = '/app';

/** Product login: once the server session is active, open the page that was requested. */
export default function LoginRoute() {
  const navigate = useNavigate();
  const from: unknown = (useLocation().state as { from?: unknown } | null)?.from;
  const target = typeof from === 'string' && /^\/(?!\/)/.test(from) ? from : HOME;
  return <LoginPage onSuccess={() => void navigate(target, { replace: true })} />;
}
