import { lazy, Suspense } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider } from './context/AuthContext';
import { ExperimentProvider } from './context/ExperimentContext';

import JoinPage from './pages/participant/JoinPage';

const DemographicsPage = lazy(() => import('./pages/participant/DemographicsPage'));
const QuestionnairePage = lazy(() => import('./pages/participant/QuestionnairePage'));
const PersonalityFeedbackPage = lazy(() => import('./pages/participant/PersonalityFeedbackPage'));
const RaceCarGamePage = lazy(() => import('./pages/participant/RaceCarGamePage'));
const TradingPage = lazy(() => import('./pages/participant/TradingPage'));
const SettlementPage = lazy(() => import('./pages/participant/SettlementPage'));
const AnalysisPage = lazy(() => import('./pages/participant/AnalysisPage'));
const EducationPage = lazy(() => import('./pages/participant/EducationPage'));
const FinalResultsPage = lazy(() => import('./pages/participant/FinalResultsPage'));
const AdminLoginPage = lazy(() => import('./pages/admin/AdminLoginPage'));
const DashboardPage = lazy(() => import('./pages/admin/DashboardPage'));

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <ExperimentProvider>
          <Suspense fallback={<div className="min-h-screen grid place-items-center text-ink-500">正在加载…</div>}>
            <Routes>
              {/* Participant flow */}
              <Route path="/" element={<JoinPage />} />
              <Route path="/demographics" element={<DemographicsPage />} />
              <Route path="/questionnaire/:phase" element={<QuestionnairePage />} />
              <Route path="/race-car-game" element={<RaceCarGamePage />} />
              <Route path="/personality-feedback" element={<PersonalityFeedbackPage />} />
              <Route path="/trading/:roundNum" element={<TradingPage />} />
              <Route path="/settlement/:roundNum" element={<SettlementPage />} />
              <Route path="/analysis" element={<AnalysisPage />} />
              <Route path="/education" element={<EducationPage />} />
              <Route path="/final-results" element={<FinalResultsPage />} />

              {/* Admin */}
              <Route path="/admin/login" element={<AdminLoginPage />} />
              <Route path="/admin" element={<DashboardPage />} />

              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Suspense>
        </ExperimentProvider>
      </AuthProvider>
    </BrowserRouter>
  );
}
