import { Router } from 'express';
import multer from 'multer';
import path from 'path';
import fs from 'fs';
import { fileURLToPath } from 'url';
import { authenticateToken, AuthRequest } from '../middleware/auth.js';
import { createAuthedSupabaseClient } from '../lib/supabase.js';

const router = Router();

interface PipelineResumeProfile {
  extracted_skills: string[];
  parsed_role: string | null;
  experience_years: number | null;
  total_skills_found?: number;
}

interface PipelineUploadResponse {
  success: boolean;
  message: string;
  data?: {
    resume_profile?: PipelineResumeProfile;
    extracted_profile?: {
      name?: string;
      email?: string;
      phone?: string;
      education?: string;
      passedOutYear?: string;
    };
    job_matches?: unknown[];
    total_jobs_analysed?: number;
    total_jobs_matched?: number;
    processing_time_ms?: number;
  };
}

// ES Module fix for __dirname
const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

// Ensure uploads directory exists
const uploadsDir = path.join(__dirname, '../uploads');
if (!fs.existsSync(uploadsDir)) {
  fs.mkdirSync(uploadsDir, { recursive: true });
}

// Configure multer storage
const storage = multer.diskStorage({
  destination: (req, file, cb) => {
    cb(null, uploadsDir);
  },
  filename: (req, file, cb) => {
    const uniqueSuffix = Date.now() + '-' + Math.round(Math.random() * 1E9);
    const ext = path.extname(file.originalname);
    cb(null, `resume-${uniqueSuffix}${ext}`);
  }
});

// File filter
const fileFilter = (req: any, file: any, cb: any) => {
  const allowedTypes = ['.pdf'];
  const ext = path.extname(file.originalname).toLowerCase();
  
  if (allowedTypes.includes(ext)) {
    cb(null, true);
  } else {
    cb(new Error('Invalid file type. Only PDF is allowed.'), false);
  }
};

const upload = multer({
  storage,
  fileFilter,
  limits: {
    fileSize: 5 * 1024 * 1024 // 5MB limit
  }
});

const pipelineBaseUrl = process.env.PIPELINE_API_URL || 'http://localhost:8000';

const callPipelineUpload = async (
  localFilePath: string,
  originalName: string,
): Promise<PipelineUploadResponse> => {
  const fileBuffer = await fs.promises.readFile(localFilePath);
  const formData = new FormData();
  formData.append(
    'file',
    new Blob([fileBuffer], { type: 'application/pdf' }),
    originalName,
  );

  const response = await fetch(`${pipelineBaseUrl}/upload-resume`, {
    method: 'POST',
    body: formData,
  });

  const result = (await response.json()) as PipelineUploadResponse;
  if (!response.ok || !result.success) {
    throw new Error(result.message || 'Pipeline extraction failed');
  }

  return result;
};

// Upload resume
router.post('/', authenticateToken, upload.single('resume'), async (req: AuthRequest, res) => {
  try {
    if (!req.file) {
      return res.status(400).json({
        success: false,
        message: 'No file uploaded'
      });
    }

    const userId = req.user!.id;
    const fileUrl = `/uploads/${req.file.filename}`;

    const pipelineResult = await callPipelineUpload(req.file.path, req.file.originalname);
    const resumeProfile = pipelineResult.data?.resume_profile;
    const extractedProfile = pipelineResult.data?.extracted_profile || {};
    const extractedSkills = Array.isArray(resumeProfile?.extracted_skills)
      ? resumeProfile!.extracted_skills
      : [];
    const parsedRole = resumeProfile?.parsed_role ?? null;
    const experienceYears =
      typeof resumeProfile?.experience_years === 'number'
        ? resumeProfile.experience_years
        : null;

    const extractedData = {
      name: extractedProfile.name || req.user!.name,
      email: extractedProfile.email || req.user!.email,
      phone: extractedProfile.phone || req.user!.phone || '',
      education: extractedProfile.education || req.user!.education || '',
      passedOutYear: extractedProfile.passedOutYear || req.user!.passedOutYear || '',
      experience: parsedRole || '',
      skills: extractedSkills,
    };

    const client = createAuthedSupabaseClient(req.accessToken!);
    const { error: profileError } = await client.from('profiles').upsert(
      {
        id: userId,
        full_name: extractedData.name,
        email: extractedData.email,
      },
      { onConflict: 'id' }
    );

    if (profileError) {
      return res.status(500).json({
        success: false,
        message: profileError.message,
      });
    }

    const { error: metadataError } = await client.auth.updateUser({
      data: {
        full_name: extractedData.name,
        name: extractedData.name,
        phone: extractedData.phone,
        education: extractedData.education,
        passed_out_year: extractedData.passedOutYear,
      },
    });

    if (metadataError) {
      console.warn('Auth metadata update warning:', metadataError.message);
    }

    const { error } = await client.from('resumes').insert({
      user_id: userId,
      file_url: fileUrl,
      extracted_skills: extractedSkills,
      parsed_role: parsedRole,
      experience_years: experienceYears,
    });

    if (error) {
      return res.status(500).json({
        success: false,
        message: error.message,
      });
    }

    res.json({
      success: true,
      message: 'Resume uploaded successfully',
      data: {
        file: {
          filename: req.file.filename,
          originalName: req.file.originalname,
          size: req.file.size,
          url: fileUrl
        },
        extractedData,
        pipeline: {
          totalJobsAnalysed: pipelineResult.data?.total_jobs_analysed ?? 0,
          totalJobsMatched: pipelineResult.data?.total_jobs_matched ?? 0,
          processingTimeMs: pipelineResult.data?.processing_time_ms ?? 0,
        }
      }
    });
  } catch (error: any) {
    console.error('Upload error:', error);
    res.status(500).json({
      success: false,
      message: error.message || 'Failed to upload resume'
    });
  }
});

// Get upload status
router.get('/status', authenticateToken, async (req: AuthRequest, res) => {
  const client = createAuthedSupabaseClient(req.accessToken!);
  const { data, error } = await client
    .from('resumes')
    .select('file_url')
    .eq('user_id', req.user!.id)
    .order('created_at', { ascending: false })
    .limit(1)
    .maybeSingle();

  if (error) {
    return res.status(500).json({
      success: false,
      message: error.message,
    });
  }

  res.json({
    success: true,
    data: {
      hasResume: !!data?.file_url,
      resumeUrl: data?.file_url || null
    }
  });
});

// Delete resume
router.delete('/', authenticateToken, async (req: AuthRequest, res) => {
  const client = createAuthedSupabaseClient(req.accessToken!);
  const { error } = await client
    .from('resumes')
    .delete()
    .eq('user_id', req.user!.id);

  if (error) {
    return res.status(500).json({
      success: false,
      message: error.message,
    });
  }

  res.json({
    success: true,
    message: 'Resume deleted successfully'
  });
});

export default router;
