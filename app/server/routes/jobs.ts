import { Router } from 'express';
import { authenticateToken, AuthRequest } from '../middleware/auth.js';
import { createAuthedSupabaseClient, parseSkillsText } from '../lib/supabase.js';

const router = Router();

interface SupabaseJobRow {
  id: number;
  company: string | null;
  job_title: string | null;
  job_function: string | null;
  vacancies: string | null;
  qualification: string | null;
  experience: string | null;
}

interface ResumeProfile {
  extracted_skills: string[];
  parsed_role: string | null;
  experience_years: number | null;
}

interface PipelineMatch {
  job_id: number;
  company: string;
  job_title: string;
  job_function: string;
  vacancies: string;
  qualification: string;
  experience_required: string;
  final_score: number;
  skill_score: number;
  role_score: number;
  experience_score: number;
  match_label: string;
  matched_skills: string[];
  missing_skills: string[];
  rank: number;
}

const mapJob = (job: SupabaseJobRow) => {
  const skills = parseSkillsText(job.qualification);

  return {
    id: String(job.id),
    title: job.job_title || 'Untitled Role',
    company: job.company || 'Unknown Company',
    location: job.job_function || 'Not specified',
    salary: 'Not specified',
    type: job.vacancies ? `${job.vacancies} openings` : 'Open',
    skills,
    matchPercentage: 60,
    postedDate: 'Recently',
    description: [job.qualification, job.experience].filter(Boolean).join(' • ') || 'See full job details',
  };
};

const pipelineBaseUrl = process.env.PIPELINE_API_URL || 'http://localhost:8000';

const getLatestResumeProfile = async (
  accessToken: string,
  userId: string,
): Promise<ResumeProfile | null> => {
  const client = createAuthedSupabaseClient(accessToken);
  const { data } = await client
    .from('resumes')
    .select('extracted_skills, parsed_role, experience_years')
    .eq('user_id', userId)
    .order('created_at', { ascending: false })
    .limit(1)
    .maybeSingle();

  if (!data || !Array.isArray(data.extracted_skills)) {
    return null;
  }

  return {
    extracted_skills: data.extracted_skills.filter(
      (skill: unknown): skill is string => typeof skill === 'string'
    ),
    parsed_role: typeof data.parsed_role === 'string' ? data.parsed_role : null,
    experience_years:
      typeof data.experience_years === 'number' ? data.experience_years : null,
  };
};

const callPipelineMatchJobs = async (
  resumeProfile: ResumeProfile,
  jobs: SupabaseJobRow[],
): Promise<PipelineMatch[]> => {
  const response = await fetch(`${pipelineBaseUrl}/match-jobs`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
    },
    body: JSON.stringify({
      resume_profile: resumeProfile,
      jobs,
    }),
  });

  const payload = await response.json();
  if (!response.ok || !payload?.success) {
    throw new Error(payload?.message || 'Pipeline matching failed');
  }

  return Array.isArray(payload?.data?.job_matches)
    ? (payload.data.job_matches as PipelineMatch[])
    : [];
};

const mapPipelineMatchToJob = (match: PipelineMatch) => ({
  id: String(match.job_id),
  title: match.job_title || 'Untitled Role',
  company: match.company || 'Unknown Company',
  location: 'Not specified',
  salary: 'Not specified',
  type: match.vacancies ? `${match.vacancies} openings` : 'Open',
  skills: parseSkillsText(match.job_function),
  matchPercentage: Math.round(match.final_score || 0),
  postedDate: 'Recently',
  description:
    [match.job_function, match.qualification, match.experience_required]
      .filter(Boolean)
      .join(' • ') || 'See full job details',
  experience: match.experience_required || 'Not specified',
  qualification: match.qualification || 'Not specified',
  matchedSkills: Array.isArray(match.matched_skills) ? match.matched_skills : [],
  missingSkills: Array.isArray(match.missing_skills) ? match.missing_skills : [],
  matchLabel: match.match_label || 'Match',
});

const getUserSkills = async (accessToken: string, userId: string): Promise<string[]> => {
  const client = createAuthedSupabaseClient(accessToken);
  const { data } = await client
    .from('resumes')
    .select('extracted_skills')
    .eq('user_id', userId)
    .order('created_at', { ascending: false })
    .limit(1)
    .maybeSingle();

  const rawSkills = data?.extracted_skills;
  if (!Array.isArray(rawSkills)) {
    return [];
  }

  return rawSkills.filter((skill): skill is string => typeof skill === 'string');
};

router.get('/', authenticateToken, async (req: AuthRequest, res) => {
  try {
    const { search, type, skills } = req.query;

    const client = createAuthedSupabaseClient(req.accessToken!);
    const { data, error } = await client
      .from('jobs')
      .select('id, company, job_title, job_function, vacancies, qualification, experience')
      .order('id', { ascending: true });

    if (error) {
      return res.status(500).json({
        success: false,
        message: error.message,
      });
    }

    const rawJobs = (data || []) as SupabaseJobRow[];
    const resumeProfile = await getLatestResumeProfile(req.accessToken!, req.user!.id);

    let jobsData = (data || []).map((job) => mapJob(job as SupabaseJobRow));

    if (resumeProfile) {
      const matchedJobs = await callPipelineMatchJobs(resumeProfile, rawJobs);
      jobsData = matchedJobs.map(mapPipelineMatchToJob);
    }

    if (search && typeof search === 'string') {
      const normalized = search.toLowerCase();
      jobsData = jobsData.filter(
        (job) =>
          job.title.toLowerCase().includes(normalized) ||
          job.company.toLowerCase().includes(normalized) ||
          job.skills.some((skill) => skill.toLowerCase().includes(normalized))
      );
    }

    if (type && typeof type === 'string') {
      const normalizedType = type.toLowerCase();
      jobsData = jobsData.filter((job) => job.type.toLowerCase().includes(normalizedType));
    }

    if (skills && typeof skills === 'string') {
      const skillList = skills.split(',').map((skill) => skill.trim().toLowerCase());
      jobsData = jobsData.filter((job) =>
        skillList.some((skill) => job.skills.some((jobSkill) => jobSkill.toLowerCase().includes(skill)))
      );
    }

    const userSkills = await getUserSkills(req.accessToken!, req.user!.id);

    const jobsWithMatchScore = jobsData.map((job) => {
      const matchingSkills = job.skills.filter((skill) =>
        userSkills.some((userSkill) => userSkill.toLowerCase() === skill.toLowerCase())
      );

      const dynamicMatch =
        job.skills.length > 0 ? Math.round((matchingSkills.length / job.skills.length) * 100) : 0;

      return {
        ...job,
        matchPercentage: Math.max(dynamicMatch, job.matchPercentage),
      };
    });

    jobsWithMatchScore.sort((a, b) => b.matchPercentage - a.matchPercentage);

    res.json({
      success: true,
      data: {
        jobs: jobsWithMatchScore,
        total: jobsWithMatchScore.length,
      },
    });
  } catch (error) {
    console.error('Get jobs error:', error);
    res.status(500).json({
      success: false,
      message: 'Failed to get jobs',
    });
  }
});

router.get('/:id', authenticateToken, async (req: AuthRequest, res) => {
  try {
    const id = Number(req.params.id);
    if (Number.isNaN(id)) {
      return res.status(400).json({
        success: false,
        message: 'Invalid job id',
      });
    }

    const client = createAuthedSupabaseClient(req.accessToken!);
    const { data, error } = await client
      .from('jobs')
      .select('id, company, job_title, job_function, vacancies, qualification, experience')
      .eq('id', id)
      .maybeSingle();

    if (error) {
      return res.status(500).json({
        success: false,
        message: error.message,
      });
    }

    if (!data) {
      return res.status(404).json({
        success: false,
        message: 'Job not found',
      });
    }

    const supabaseJob = data as SupabaseJobRow;
    const resumeProfile = await getLatestResumeProfile(req.accessToken!, req.user!.id);

    let job = mapJob(supabaseJob);
    if (resumeProfile) {
      const matches = await callPipelineMatchJobs(resumeProfile, [supabaseJob]);
      if (matches.length > 0) {
        job = mapPipelineMatchToJob(matches[0]);
      }
    }
    const userSkills = await getUserSkills(req.accessToken!, req.user!.id);
    const matchingSkills = job.skills.filter((skill) =>
      userSkills.some((userSkill) => userSkill.toLowerCase() === skill.toLowerCase())
    );

    const matchScore =
      job.skills.length > 0 ? Math.round((matchingSkills.length / job.skills.length) * 100) : 0;

    res.json({
      success: true,
      data: {
        job: {
          ...job,
          matchPercentage: Math.max(matchScore, job.matchPercentage),
        },
      },
    });
  } catch (error) {
    console.error('Get job error:', error);
    res.status(500).json({
      success: false,
      message: 'Failed to get job',
    });
  }
});

router.post('/:id/apply', authenticateToken, async (req: AuthRequest, res) => {
  try {
    const id = Number(req.params.id);
    if (Number.isNaN(id)) {
      return res.status(400).json({
        success: false,
        message: 'Invalid job id',
      });
    }

    const client = createAuthedSupabaseClient(req.accessToken!);
    const { data: existingRecommendation } = await client
      .from('recommendations')
      .select('id')
      .eq('user_id', req.user!.id)
      .eq('job_id', id)
      .maybeSingle();

    if (!existingRecommendation) {
      const { error } = await client.from('recommendations').insert({
        user_id: req.user!.id,
        job_id: id,
        match_score: 0,
      });

      if (error) {
        return res.status(500).json({
          success: false,
          message: error.message,
        });
      }
    }

    res.json({
      success: true,
      message: 'Application submitted successfully',
      data: {
        jobId: String(id),
        appliedAt: new Date().toISOString(),
      },
    });
  } catch (error) {
    console.error('Apply error:', error);
    res.status(500).json({
      success: false,
      message: 'Failed to submit application',
    });
  }
});

export default router;
