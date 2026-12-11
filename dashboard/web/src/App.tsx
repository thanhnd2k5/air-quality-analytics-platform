import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { AppLayout } from './layout/AppLayout'
import { AdvicePage } from './pages/AdvicePage'
import { AlertsPage } from './pages/AlertsPage'
import { ClustersPage } from './pages/ClustersPage'
import { FlipAlertPage } from './pages/FlipAlertPage'
import { ForecastLevelsPage } from './pages/ForecastLevelsPage'
import { SensorFaultPage } from './pages/SensorFaultPage'
import { MapPage } from './pages/MapPage'
import { OlapPage } from './pages/OlapPage'
import { OverviewPage } from './pages/OverviewPage'
import { PolicyAuditPage } from './pages/PolicyAuditPage'
import { PredictionsPage } from './pages/PredictionsPage'
import { QualityPage } from './pages/QualityPage'
import { ReplayPage } from './pages/ReplayPage'
import { GuardianPage } from './pages/GuardianPage'
import { WeatherPage } from './pages/WeatherPage'

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<AppLayout />}>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/phan-cum" element={<ClustersPage />} />
          <Route path="/thoi-tiet" element={<WeatherPage />} />
          <Route path="/du-bao" element={<PredictionsPage />} />
          <Route path="/canh-bao" element={<AlertsPage />} />
          <Route path="/chinh-sach" element={<PolicyAuditPage />} />
          <Route path="/olap" element={<OlapPage />} />
          <Route path="/chat-luong" element={<QualityPage />} />
          <Route path="/ban-do" element={<MapPage />} />
          <Route path="/may-do-hong" element={<SensorFaultPage />} />
          <Route path="/doi-trang-thai" element={<FlipAlertPage />} />
          <Route path="/bao-truoc" element={<ForecastLevelsPage />} />
          <Route path="/loi-khuyen" element={<AdvicePage />} />
          {/* not in the sidebar: demo by URL, e.g. /phat-lai?moc=2016-12-20 17:00&tram=Wanshouxigong */}
          <Route path="/phat-lai" element={<ReplayPage />} />
          <Route path="/nguoi-gac" element={<GuardianPage />} />
          {/* old sketch URL (simulated numbers, removed) now opens the real view */}
          <Route path="/phac-thao-nguoi-gac" element={<Navigate to="/nguoi-gac" replace />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
