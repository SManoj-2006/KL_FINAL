import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { jobsAPI } from '@/services/api';
import { Card, CardContent } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { ArrowLeft, Building2, Briefcase, Loader2 } from 'lucide-react';

interface JobDetailsData {
  id: string;
  title: string;
  company: string;
  location: string;
  salary: string;
  type: string;
  skills: string[];
  matchPercentage: number;
  postedDate: string;
  description?: string;
  experience?: string;
  qualification?: string;
  matchedSkills?: string[];
  missingSkills?: string[];
  matchLabel?: string;
}

export function JobDetails() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [job, setJob] = useState<JobDetailsData | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const fetchJob = async () => {
      if (!id) {
        setError('Invalid job id');
        setIsLoading(false);
        return;
      }

      try {
        setIsLoading(true);
        const response = await jobsAPI.getJob(id);
        setJob(response.data.job as JobDetailsData);
      } catch (err: any) {
        setError(err.message || 'Failed to load job details');
      } finally {
        setIsLoading(false);
      }
    };

    fetchJob();
  }, [id]);

  if (isLoading) {
    return (
      <div className="min-h-screen bg-slate-50 py-12 lg:py-20">
        <div className="mx-auto max-w-5xl px-4 sm:px-6 lg:px-8">
          <div className="flex flex-col items-center justify-center py-20">
            <Loader2 className="h-10 w-10 animate-spin text-blue-600 mb-4" />
            <p className="text-slate-600">Loading job details...</p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 py-12 lg:py-20">
      <div className="mx-auto max-w-5xl px-4 sm:px-6 lg:px-8">
        <Button
          variant="outline"
          className="mb-6 border-slate-300"
          onClick={() => navigate('/recommendations')}
        >
          <ArrowLeft className="h-4 w-4 mr-2" />
          Back to Recommendations
        </Button>

        {error && (
          <Alert variant="destructive" className="mb-6">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {job && (
          <Card className="border-slate-200 shadow-sm">
            <CardContent className="p-8 space-y-8">
              <div className="flex flex-col md:flex-row md:items-start md:justify-between gap-4">
                <div>
                  <h1 className="text-3xl font-bold text-slate-900">{job.title}</h1>
                  <div className="mt-2 flex items-center gap-2 text-slate-600">
                    <Building2 className="h-4 w-4" />
                    <span>{job.company}</span>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <Badge className="bg-blue-600 text-white">{job.matchPercentage}% Match</Badge>
                  {job.matchLabel && <Badge variant="outline">{job.matchLabel}</Badge>}
                </div>
              </div>

              <div className="grid sm:grid-cols-2 gap-6">
                <div>
                  <p className="text-sm font-medium text-slate-500 uppercase tracking-wider">Experience</p>
                  <p className="mt-1 text-slate-900">{job.experience || 'Not specified'}</p>
                </div>
                <div>
                  <p className="text-sm font-medium text-slate-500 uppercase tracking-wider">Qualification</p>
                  <p className="mt-1 text-slate-900">{job.qualification || 'Not specified'}</p>
                </div>
              </div>

              <div>
                <p className="text-sm font-medium text-slate-500 uppercase tracking-wider">Job Description</p>
                <p className="mt-2 text-slate-800 leading-relaxed">{job.description || 'No description available'}</p>
              </div>

              <div>
                <p className="text-sm font-medium text-slate-500 uppercase tracking-wider mb-2">Required Skills</p>
                <div className="flex flex-wrap gap-2">
                  {(job.skills || []).map((skill) => (
                    <Badge key={skill} variant="outline" className="border-blue-200 text-blue-700 bg-blue-50">
                      {skill}
                    </Badge>
                  ))}
                </div>
              </div>

              <div className="grid md:grid-cols-2 gap-6">
                <div>
                  <p className="text-sm font-medium text-emerald-700 uppercase tracking-wider mb-2">Matched Skills</p>
                  <div className="flex flex-wrap gap-2">
                    {(job.matchedSkills || []).length > 0 ? (
                      (job.matchedSkills || []).map((skill) => (
                        <Badge key={skill} variant="outline" className="border-emerald-200 text-emerald-700 bg-emerald-50">
                          {skill}
                        </Badge>
                      ))
                    ) : (
                      <p className="text-sm text-slate-500">No direct matched skills</p>
                    )}
                  </div>
                </div>

                <div>
                  <p className="text-sm font-medium text-amber-700 uppercase tracking-wider mb-2">Skills to Learn</p>
                  <div className="flex flex-wrap gap-2">
                    {(job.missingSkills || []).length > 0 ? (
                      (job.missingSkills || []).map((skill) => (
                        <Badge key={skill} variant="outline" className="border-amber-200 text-amber-700 bg-amber-50">
                          {skill}
                        </Badge>
                      ))
                    ) : (
                      <p className="text-sm text-slate-500">Great fit! No major skill gaps.</p>
                    )}
                  </div>
                </div>
              </div>

              <div className="pt-2">
                <Button className="bg-blue-600 hover:bg-blue-700 text-white">
                  <Briefcase className="h-4 w-4 mr-2" />
                  Apply Now
                </Button>
              </div>
            </CardContent>
          </Card>
        )}
      </div>
    </div>
  );
}
