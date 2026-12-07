package provider

import (
	"context"
	"fmt"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"testing"
	"time"

	"github.com/hashicorp/terraform-plugin-framework/providerserver"
	"github.com/hashicorp/terraform-plugin-go/tfprotov6"
	"github.com/hashicorp/terraform-plugin-testing/helper/resource"
	"github.com/hashicorp/terraform-plugin-testing/plancheck"
	"github.com/hashicorp/terraform-plugin-testing/terraform"
)

// Acceptance tests run real `terraform plan/apply/destroy` against a real DevPlat server. They run only with TF_ACC=1.
// If PLATFORM_URL is not set, TestMain starts the Python server from ../src on a free port.

var protoV6 = map[string]func() (tfprotov6.ProviderServer, error){
	"devplat": providerserver.NewProtocol6WithError(New("test")()),
}

func TestMain(m *testing.M) {
	if os.Getenv("TF_ACC") != "" && os.Getenv("PLATFORM_URL") == "" {
		stop, err := startServer()
		if err != nil {
			fmt.Fprintln(os.Stderr, "could not start DevPlat server:", err)
			os.Exit(1)
		}
		code := m.Run()
		stop()
		os.Exit(code)
	}
	os.Exit(m.Run())
}

func startServer() (func(), error) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return nil, err
	}
	port := l.Addr().(*net.TCPAddr).Port
	l.Close()
	src, _ := filepath.Abs("../../../src")
	py := os.Getenv("PYTHON")
	if py == "" {
		py = "python3"
	}
	cmd := exec.Command(py, "-m", "devplat.server", "--port", fmt.Sprint(port))
	cmd.Env = append(os.Environ(), "PYTHONPATH="+src, "PLATFORM_TOKEN=tf-acc-token")
	cmd.Stderr = os.Stderr
	if err := cmd.Start(); err != nil {
		return nil, err
	}
	url := fmt.Sprintf("http://127.0.0.1:%d", port)
	for i := 0; i < 100; i++ {
		if r, err := http.Get(url + "/health"); err == nil && r.StatusCode == 200 {
			r.Body.Close()
			os.Setenv("PLATFORM_URL", url)
			os.Setenv("PLATFORM_TOKEN", "tf-acc-token")
			return func() { _ = cmd.Process.Kill(); _ = cmd.Wait() }, nil
		}
		time.Sleep(100 * time.Millisecond)
	}
	_ = cmd.Process.Kill()
	return nil, fmt.Errorf("server on %s did not become healthy", url)
}

func apiClient() *Client { return NewClient(os.Getenv("PLATFORM_URL"), os.Getenv("PLATFORM_TOKEN")) }

func checkDestroyed(s *terraform.State) error {
	for _, rs := range s.RootModule().Resources {
		if rs.Type != "devplat_project" {
			continue
		}
		if _, err := apiClient().Get(context.Background(), rs.Primary.ID); !IsNotFound(err) {
			return fmt.Errorf("project %s still exists after destroy (err=%v)", rs.Primary.ID, err)
		}
	}
	return nil
}

func projectConfig(name, region, extra string) string {
	return fmt.Sprintf(`
resource "devplat_project" "test" {
  name   = %q
  region = %q
  %s
}`, name, region, extra)
}

func captureID(dst *string) resource.TestCheckFunc {
	return func(s *terraform.State) error {
		*dst = s.RootModule().Resources["devplat_project.test"].Primary.ID
		return nil
	}
}

func sameID(want *string, same bool) resource.TestCheckFunc {
	return func(s *terraform.State) error {
		got := s.RootModule().Resources["devplat_project.test"].Primary.ID
		if (got == *want) != same {
			return fmt.Errorf("id was %s, now %s (expected same=%v)", *want, got, same)
		}
		return nil
	}
}

func TestAccProject_lifecycle(t *testing.T) {
	var id1, id2 string
	resource.Test(t, resource.TestCase{
		ProtoV6ProviderFactories: protoV6,
		CheckDestroy:             checkDestroyed,
		Steps: []resource.TestStep{
			{ // create with defaults: tier must be the API default, description unset
				Config: projectConfig("tf-lifecycle", "us-east", ""),
				Check: resource.ComposeAggregateTestCheckFunc(
					resource.TestMatchResourceAttr("devplat_project.test", "id", regexp.MustCompile(`^prj_[a-z0-9]{8}$`)),
					resource.TestCheckResourceAttr("devplat_project.test", "tier", "free"),
					resource.TestCheckNoResourceAttr("devplat_project.test", "description"),
					resource.TestMatchResourceAttr("devplat_project.test", "created_at", regexp.MustCompile(`^\d{4}-\d\d-\d\dT`)),
					captureID(&id1),
				),
			},
			{ // rename + description + tier: updated in place, same ID
				Config: projectConfig("tf-lifecycle-renamed", "us-east", `tier = "pro"
  description = "managed by terraform"`),
				ConfigPlanChecks: resource.ConfigPlanChecks{PreApply: []plancheck.PlanCheck{
					plancheck.ExpectResourceAction("devplat_project.test", plancheck.ResourceActionUpdate)}},
				Check: resource.ComposeAggregateTestCheckFunc(
					resource.TestCheckResourceAttr("devplat_project.test", "name", "tf-lifecycle-renamed"),
					resource.TestCheckResourceAttr("devplat_project.test", "tier", "pro"),
					resource.TestCheckResourceAttr("devplat_project.test", "description", "managed by terraform"),
					sameID(&id1, true),
				),
			},
			{ // removing description and tier from config clears description and reverts tier to the default
				Config: projectConfig("tf-lifecycle-renamed", "us-east", ""),
				ConfigPlanChecks: resource.ConfigPlanChecks{PreApply: []plancheck.PlanCheck{
					plancheck.ExpectResourceAction("devplat_project.test", plancheck.ResourceActionUpdate)}},
				Check: resource.ComposeAggregateTestCheckFunc(
					resource.TestCheckNoResourceAttr("devplat_project.test", "description"),
					resource.TestCheckResourceAttr("devplat_project.test", "tier", "free"),
					sameID(&id1, true),
				),
			},
			{ // region is immutable in the API: Terraform must plan a replacement, not an update that would fail
				Config: projectConfig("tf-lifecycle-renamed", "eu-west", ""),
				ConfigPlanChecks: resource.ConfigPlanChecks{PreApply: []plancheck.PlanCheck{
					plancheck.ExpectResourceAction("devplat_project.test", plancheck.ResourceActionDestroyBeforeCreate)}},
				Check: resource.ComposeAggregateTestCheckFunc(
					resource.TestCheckResourceAttr("devplat_project.test", "region", "eu-west"),
					captureID(&id2),
					sameID(&id1, false),
				),
			},
			{ // import by ID reproduces the same state
				ResourceName:      "devplat_project.test",
				ImportState:       true,
				ImportStateVerify: true,
			},
		},
	})
}

func TestAccProject_recreatedAfterOutOfBandDelete(t *testing.T) {
	var id string
	cfg := projectConfig("tf-drift", "ap-south", "")
	resource.Test(t, resource.TestCase{
		ProtoV6ProviderFactories: protoV6,
		CheckDestroy:             checkDestroyed,
		Steps: []resource.TestStep{
			{Config: cfg, Check: captureID(&id)},
			{
				PreConfig: func() {
					if err := apiClient().Delete(context.Background(), id); err != nil {
						t.Fatalf("out-of-band delete failed: %v", err)
					}
				},
				Config: cfg,
				ConfigPlanChecks: resource.ConfigPlanChecks{PreApply: []plancheck.PlanCheck{
					plancheck.ExpectResourceAction("devplat_project.test", plancheck.ResourceActionCreate)}},
				Check: sameID(&id, false),
			},
		},
	})
}

func TestAccProject_apiErrorsReachTheUserUnchanged(t *testing.T) {
	resource.Test(t, resource.TestCase{
		ProtoV6ProviderFactories: protoV6,
		Steps: []resource.TestStep{
			{ // same catalog message the CLI, MCP server and Console show (src/devplat/errors.py)
				Config:      projectConfig("Bad_Name", "us-east", ""),
				ExpectError: regexp.MustCompile(`Name must be 3-40 characters of lowercase letters, digits and\s+hyphens`),
			},
			{
				Config: `
resource "devplat_project" "a" {
  name   = "tf-dup"
  region = "us-east"
}
resource "devplat_project" "b" {
  name       = "tf-dup"
  region     = "eu-west"
  depends_on = [devplat_project.a]
}`,
				ExpectError: regexp.MustCompile(`A project with that name already exists`),
			},
		},
	})
}
