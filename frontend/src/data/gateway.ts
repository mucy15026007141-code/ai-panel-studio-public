import { httpGateway } from './http-gateway'
import { createMockGateway } from './mock-gateway'

export const mockMode = import.meta.env.VITE_DATA_SOURCE !== 'http'
export const discussions = mockMode ? createMockGateway(window.localStorage) : httpGateway
