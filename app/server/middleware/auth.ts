import { Request, Response, NextFunction } from 'express';
import { supabase } from '../lib/supabase.js';

export interface AuthRequest extends Request {
  user?: {
    id: string;
    email: string;
    name: string;
    phone?: string;
    education?: string;
    passedOutYear?: string;
  };
  accessToken?: string;
}

export const authenticateToken = async (req: AuthRequest, res: Response, next: NextFunction) => {
  const authHeader = req.headers['authorization'];
  const token = authHeader && authHeader.split(' ')[1];

  if (!token) {
    return res.status(401).json({ 
      success: false, 
      message: 'Access token required' 
    });
  }

  try {
    const { data, error } = await supabase.auth.getUser(token);

    if (error || !data.user) {
      return res.status(403).json({
        success: false,
        message: 'Invalid or expired token'
      });
    }

    const user = data.user;
    const fullName =
      (typeof user.user_metadata?.full_name === 'string' && user.user_metadata.full_name) ||
      (typeof user.user_metadata?.name === 'string' && user.user_metadata.name) ||
      user.email ||
      'User';

    req.user = {
      id: user.id,
      email: user.email || '',
      name: fullName,
      phone:
        typeof user.user_metadata?.phone === 'string'
          ? user.user_metadata.phone
          : '',
      education:
        typeof user.user_metadata?.education === 'string'
          ? user.user_metadata.education
          : '',
      passedOutYear:
        typeof user.user_metadata?.passed_out_year === 'string'
          ? user.user_metadata.passed_out_year
          : typeof user.user_metadata?.passedOutYear === 'string'
            ? user.user_metadata.passedOutYear
            : '',
    };
    req.accessToken = token;
    next();
  } catch {
    return res.status(403).json({ 
      success: false, 
      message: 'Invalid or expired token' 
    });
  }
};
