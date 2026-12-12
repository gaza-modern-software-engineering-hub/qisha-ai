import { Outlet, type RouteObject } from 'react-router';
import FoundationPage from '../pages/FoundationPage';
import NotFoundPage from '../pages/NotFoundPage';
import { useDocumentLocale } from '../i18n/useLocale';

function Root() {
  useDocumentLocale();
  return <Outlet />;
}

export const routes: RouteObject[] = [
  {
    element: <Root />,
    children: [
      { path: '/', element: <FoundationPage /> },
      { path: '*', element: <NotFoundPage /> },
    ],
  },
];
