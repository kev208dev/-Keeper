import { ApiError } from './httpApi'
import type { KeeperApi } from './types'

// 서버 없이 화면만 볼 때 쓰는 구현. 데이터를 지어내지 않고 연동 전 상태를 그대로 보여준다
export function createPreviewApi(): KeeperApi {
  return {
    getDashboard: async () => ({
      store: {
        name: 'My Store',
        voice: 'F1',
        assistant: {
          intro: '',
          hours: '',
          location: '',
          paymentGuide: '',
          refundPolicy: '',
          accessGuide: '',
          contact: '',
          faqs: [],
        },
      },
      integration: { status: 'waiting', lastSeenAt: null },
      cameras: [],
      alerts: [],
      clips: [],
      inquiries: [],
      notificationSettings: { push: false, alert: true, door: true, inquiry: true, camera: true, sound: true },
    }),
    getAlerts: async () => [],
    getAlert: async () => {
      throw new ApiError(404, 'Alert not found.')
    },
    getMediaUrl: async () => {
      throw new ApiError(404, 'Video not found.')
    },
    uploadRecording: async () => {
      throw new ApiError(404, 'Camera not found.')
    },
    confirmAlert: async () => {},
    markInquiryRead: async () => {},
    replyInquiry: async () => {
      throw new ApiError(404, 'Inquiry not found.')
    },
    renameStore: async () => {},
    updateKioskVoice: async () => {},
    updateAssistantConfig: async () => {},
    updateNotificationSettings: async () => {},
    getNotices: async () => [],
  }
}
