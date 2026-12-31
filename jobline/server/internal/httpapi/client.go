package httpapi

import (
	"context"

	"jobline/server/internal/api/client"
	"jobline/server/internal/jobs"
)

// clientSide answers the calls of client.yaml.
type clientSide struct{ jobs *jobs.Service }

var _ client.StrictServerInterface = clientSide{}

func (c clientSide) EnqueueJob(ctx context.Context, call client.EnqueueJobRequestObject) (client.EnqueueJobResponseObject, error) {
	job, made, err := c.jobs.Enqueue(ctx, *call.Body)
	if err != nil {
		return nil, err
	}
	if made {
		return client.EnqueueJob201JSONResponse(job), nil
	}
	return client.EnqueueJob200JSONResponse(job), nil
}

func (c clientSide) GetJob(ctx context.Context, call client.GetJobRequestObject) (client.GetJobResponseObject, error) {
	job, err := c.jobs.Get(ctx, call.Job)
	return client.GetJob200JSONResponse(job), err
}

func (c clientSide) ReleaseJob(ctx context.Context, call client.ReleaseJobRequestObject) (client.ReleaseJobResponseObject, error) {
	job, err := c.jobs.Release(ctx, call.Job, call.Body.Holder)
	return client.ReleaseJob200JSONResponse(job), err
}

func (c clientSide) ReleaseByKey(ctx context.Context, call client.ReleaseByKeyRequestObject) (client.ReleaseByKeyResponseObject, error) {
	return client.ReleaseByKey204Response{}, c.jobs.ReleaseByKey(ctx, *call.Body)
}

func (c clientSide) RerunJob(ctx context.Context, call client.RerunJobRequestObject) (client.RerunJobResponseObject, error) {
	job, err := c.jobs.Rerun(ctx, call.Job, *call.Body)
	return client.RerunJob200JSONResponse(job), err
}

func (c clientSide) ListFailed(ctx context.Context, call client.ListFailedRequestObject) (client.ListFailedResponseObject, error) {
	page, err := c.jobs.Failed(ctx, call.Params)
	return client.ListFailed200JSONResponse(page), err
}

func (c clientSide) RerunFailed(ctx context.Context, call client.RerunFailedRequestObject) (client.RerunFailedResponseObject, error) {
	reran, err := c.jobs.RerunFailed(ctx, *call.Body)
	return client.RerunFailed200JSONResponse(reran), err
}
