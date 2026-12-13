import { create } from 'zustand';

type WorkspaceState = { hospitalId: string | null; setHospitalId: (id: string | null) => void };
export const useWorkspace = create<WorkspaceState>((set) => ({ hospitalId: null, setHospitalId: (hospitalId) => set({ hospitalId }) }));
