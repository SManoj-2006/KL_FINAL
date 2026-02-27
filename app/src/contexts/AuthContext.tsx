import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { authAPI, APIError } from '@/services/api';

interface User {
  id: string;
  name: string;
  email: string;
  phone?: string;
  education?: string;
  passedOutYear?: string;
}

interface AuthContextType {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  isBackendAvailable: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (
    name: string,
    email: string,
    password: string,
    extra?: {
      phone?: string;
      education?: string;
      passedOutYear?: string;
    }
  ) => Promise<void>;
  logout: () => void;
  error: string | null;
  clearError: () => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isBackendAvailable, setIsBackendAvailable] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Check for existing token on mount
  useEffect(() => {
    const checkAuth = async () => {
      const token = localStorage.getItem('token');
      if (token) {
        try {
          const response = await authAPI.getCurrentUser();
          setUser(response.data.user);
          setIsBackendAvailable(true);
        } catch (err: any) {
          // Token is invalid or expired
          localStorage.removeItem('token');
          if (err instanceof APIError && err.message.includes('Network error')) {
            setIsBackendAvailable(false);
          }
        }
      }
      setIsLoading(false);
    };

    checkAuth();
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    setIsLoading(true);
    setError(null);
    
    try {
      const response = await authAPI.login(email, password);
      const { token, user } = response.data;
      
      localStorage.setItem('token', token);
      setUser(user);
      setIsBackendAvailable(true);
    } catch (err: any) {
      setError(err.message || 'Login failed');
      if (err instanceof APIError && err.message.includes('Network error')) {
        setIsBackendAvailable(false);
      }
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const register = useCallback(async (
    name: string,
    email: string,
    password: string,
    extra?: {
      phone?: string;
      education?: string;
      passedOutYear?: string;
    }
  ) => {
    setIsLoading(true);
    setError(null);
    
    try {
      const response = await authAPI.register(name, email, password, extra);
      const { token, user } = response.data;
      
      localStorage.setItem('token', token);
      setUser(user);
      setIsBackendAvailable(true);
    } catch (err: any) {
      setError(err.message || 'Registration failed');
      if (err instanceof APIError && err.message.includes('Network error')) {
        setIsBackendAvailable(false);
      }
      throw err;
    } finally {
      setIsLoading(false);
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await authAPI.logout();
    } catch (err) {
      // Ignore logout errors
    } finally {
      localStorage.removeItem('token');
      setUser(null);
    }
  }, []);

  const clearError = useCallback(() => {
    setError(null);
  }, []);

  const value: AuthContextType = {
    user,
    isAuthenticated: !!user,
    isLoading,
    isBackendAvailable,
    login,
    register,
    logout,
    error,
    clearError,
  };

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
