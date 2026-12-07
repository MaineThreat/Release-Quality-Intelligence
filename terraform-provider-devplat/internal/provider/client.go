package provider

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"time"
)

// Project mirrors components.schemas.Project in src/devplat/api/openapi.json. contract_test.go fails if the JSON
// tags here and the spec's properties ever disagree.
type Project struct {
	ID          string  `json:"id"`
	Name        string  `json:"name"`
	Region      string  `json:"region"`
	Tier        string  `json:"tier"`
	Description *string `json:"description"`
	CreatedAt   string  `json:"created_at"`
}

// APIError carries the API's error code and its user-facing message unchanged.
type APIError struct {
	Status  int
	Code    string `json:"code"`
	Message string `json:"message"`
}

func (e *APIError) Error() string { return fmt.Sprintf("%s (%s)", e.Message, e.Code) }

// IsNotFound reports whether err is the API's 404 not_found.
func IsNotFound(err error) bool {
	if e, ok := err.(*APIError); ok {
		return e.Status == http.StatusNotFound
	}
	return false
}

// Client is a minimal hand-written client; the Python client is generated, this one is checked by contract tests.
type Client struct {
	Endpoint string
	Token    string
	HTTP     *http.Client
}

func NewClient(endpoint, token string) *Client {
	return &Client{Endpoint: endpoint, Token: token, HTTP: &http.Client{Timeout: 15 * time.Second}}
}

func (c *Client) do(ctx context.Context, method, path string, body any, out any) error {
	var rdr *bytes.Reader
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return err
		}
		rdr = bytes.NewReader(b)
	} else {
		rdr = bytes.NewReader(nil)
	}
	req, err := http.NewRequestWithContext(ctx, method, c.Endpoint+path, rdr)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "Bearer "+c.Token)
	req.Header.Set("Content-Type", "application/json")
	resp, err := c.HTTP.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 400 {
		var env struct {
			Error APIError `json:"error"`
		}
		if err := json.NewDecoder(resp.Body).Decode(&env); err != nil {
			return fmt.Errorf("HTTP %d from %s %s", resp.StatusCode, method, path)
		}
		env.Error.Status = resp.StatusCode
		return &env.Error
	}
	if out != nil && resp.StatusCode != http.StatusNoContent {
		return json.NewDecoder(resp.Body).Decode(out)
	}
	return nil
}

func (c *Client) Create(ctx context.Context, body map[string]any) (*Project, error) {
	var p Project
	return &p, c.do(ctx, http.MethodPost, "/v1/projects", body, &p)
}

func (c *Client) Get(ctx context.Context, id string) (*Project, error) {
	var p Project
	return &p, c.do(ctx, http.MethodGet, "/v1/projects/"+id, nil, &p)
}

func (c *Client) Update(ctx context.Context, id string, body map[string]any) (*Project, error) {
	var p Project
	return &p, c.do(ctx, http.MethodPatch, "/v1/projects/"+id, body, &p)
}

func (c *Client) Delete(ctx context.Context, id string) error {
	return c.do(ctx, http.MethodDelete, "/v1/projects/"+id, nil, nil)
}
