"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { ProjectForm } from "@/components/ProjectForm";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { api } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { useApi } from "@/lib/useApi";

export default function ProjectsPage() {
  const router = useRouter();
  const [showForm, setShowForm] = useState(false);
  const projects = useApi(() => api.projects(), []);

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Projects</h1>
          <p className="subtitle">Each project is a validated mlops.yaml stored by the platform.</p>
        </div>
        <button
          type="button"
          className={showForm ? "button button-secondary" : "button"}
          onClick={() => setShowForm((value) => !value)}
          aria-expanded={showForm}
        >
          {showForm ? "Cancel" : "New project"}
        </button>
      </div>

      {showForm ? (
        <section className="card">
          <h2>Create a project</h2>
          <ProjectForm onCreated={(project) => router.push(`/projects/${project.id}`)} />
        </section>
      ) : null}

      {projects.status === "loading" ? <LoadingState label="Loading projects" /> : null}
      {projects.status === "error" ? (
        <ErrorState error={projects.error} onRetry={projects.reload} />
      ) : null}
      {projects.status === "success" && projects.data.length === 0 && !showForm ? (
        <EmptyState
          title="No projects yet"
          action={
            <button type="button" className="button" onClick={() => setShowForm(true)}>
              Create your first project
            </button>
          }
        >
          A project points at a dataset and lists the models to train.
        </EmptyState>
      ) : null}
      {projects.status === "success" && projects.data.length > 0 ? (
        <div className="card table-wrap">
          <table>
            <thead>
              <tr>
                <th>Project</th>
                <th>Dataset target</th>
                <th>Models</th>
                <th>Registry name</th>
                <th>Created</th>
              </tr>
            </thead>
            <tbody>
              {projects.data.map((project) => (
                <tr key={project.id}>
                  <td>
                    <Link href={`/projects/${project.id}`}>{project.id}</Link>
                    {project.description ? (
                      <div className="hint">{project.description}</div>
                    ) : null}
                  </td>
                  <td>{project.dataset.target}</td>
                  <td>{project.models.join(", ")}</td>
                  <td className="mono">{project.model_name}</td>
                  <td>{formatDate(project.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </>
  );
}
