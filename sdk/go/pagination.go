package voxpipe

import (
	"context"
	"errors"
	"fmt"
)

// CursorPage is the common shape used by cursor-paginated VoxPipe endpoints.
type CursorPage[T any] struct {
	Items      []T
	NextCursor string
	HasMore    bool
}

// WalkCursorPages visits every item while enforcing a finite page budget and
// rejecting repeated or missing cursors. The caller owns endpoint-specific
// decoding and authorization.
func WalkCursorPages[T any](ctx context.Context, maxPages int, fetch func(context.Context, string) (CursorPage[T], error), visit func(T) error) error {
	if maxPages < 1 {
		return errors.New("voxpipe: maxPages must be positive")
	}
	if fetch == nil || visit == nil {
		return errors.New("voxpipe: fetch and visit callbacks are required")
	}
	cursor := ""
	seen := map[string]struct{}{}
	for pageNumber := 1; pageNumber <= maxPages; pageNumber++ {
		if err := ctx.Err(); err != nil {
			return err
		}
		page, err := fetch(ctx, cursor)
		if err != nil {
			return fmt.Errorf("voxpipe: fetch page %d: %w", pageNumber, err)
		}
		for _, item := range page.Items {
			if err := visit(item); err != nil {
				return fmt.Errorf("voxpipe: visit page %d: %w", pageNumber, err)
			}
		}
		if !page.HasMore {
			return nil
		}
		if page.NextCursor == "" {
			return errors.New("voxpipe: page reports more results without a next cursor")
		}
		if _, ok := seen[page.NextCursor]; ok {
			return errors.New("voxpipe: pagination cursor repeated")
		}
		seen[page.NextCursor] = struct{}{}
		cursor = page.NextCursor
	}
	return fmt.Errorf("voxpipe: pagination exceeded the %d-page safety limit", maxPages)
}
