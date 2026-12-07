package provider

import (
	"context"
	"encoding/json"
	"os"
	"reflect"
	"sort"
	"strings"
	"testing"

	"github.com/hashicorp/terraform-plugin-framework/resource"
	rschema "github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/types"
)

func TestUpgradeV0RenamesPlanToTier(t *testing.T) {
	old := projectModelV0{ID: types.StringValue("prj_12345678"), Name: types.StringValue("web"), Region: types.StringValue("us-east"),
		Plan: types.StringValue("pro"), Description: types.StringNull(), CreatedAt: types.StringValue("2026-01-01T00:00:00Z")}
	got := upgradeV0(old)
	if got.Tier.ValueString() != "pro" || got.ID != old.ID || got.Name != old.Name || !got.Description.IsNull() {
		t.Fatalf("bad upgrade: %+v", got)
	}
}

func TestUpgradeV0DefaultsMissingPlan(t *testing.T) {
	for _, plan := range []types.String{types.StringNull(), types.StringValue("")} {
		if got := upgradeV0(projectModelV0{Plan: plan}); got.Tier.ValueString() != DefaultTier {
			t.Fatalf("plan=%v upgraded to tier %q, want %q", plan, got.Tier.ValueString(), DefaultTier)
		}
	}
}

func TestUpgraderRegisteredForV0(t *testing.T) {
	ups := (&projectResource{}).UpgradeState(context.Background())
	if _, ok := ups[0]; !ok || ups[0].PriorSchema == nil {
		t.Fatal("no v0 state upgrader with a prior schema")
	}
	var resp resource.SchemaResponse
	(&projectResource{}).Schema(context.Background(), resource.SchemaRequest{}, &resp)
	if resp.Schema.Version != 1 {
		t.Fatalf("schema version %d, want 1", resp.Schema.Version)
	}
}

// --- contract tests against the shared spec: the provider must not drift from the API -----------------------------

func loadJSON(t *testing.T, p string) map[string]any {
	t.Helper()
	b, err := os.ReadFile(p)
	if err != nil {
		t.Fatal(err)
	}
	var m map[string]any
	if err := json.Unmarshal(b, &m); err != nil {
		t.Fatal(err)
	}
	return m
}

func specSchema(t *testing.T, name string) map[string]any {
	spec := loadJSON(t, "../../../src/devplat/api/openapi.json")
	return spec["components"].(map[string]any)["schemas"].(map[string]any)[name].(map[string]any)
}

func keys(m map[string]any) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func TestContractProjectStructMatchesSpec(t *testing.T) {
	var tags []string
	rt := reflect.TypeOf(Project{})
	for i := 0; i < rt.NumField(); i++ {
		tags = append(tags, strings.Split(rt.Field(i).Tag.Get("json"), ",")[0])
	}
	sort.Strings(tags)
	want := keys(specSchema(t, "Project")["properties"].(map[string]any))
	if !reflect.DeepEqual(tags, want) {
		t.Fatalf("Go Project fields %v != spec Project properties %v", tags, want)
	}
}

func TestContractResourceCoversEveryCreatableField(t *testing.T) {
	var resp resource.SchemaResponse
	(&projectResource{}).Schema(context.Background(), resource.SchemaRequest{}, &resp)
	for _, f := range keys(specSchema(t, "ProjectCreate")["properties"].(map[string]any)) {
		if _, ok := resp.Schema.Attributes[f]; !ok {
			t.Errorf("spec field %q has no Terraform attribute", f)
		}
	}
}

func TestContractDefaultsMatchSpecAndScenarios(t *testing.T) {
	tier := specSchema(t, "ProjectCreate")["properties"].(map[string]any)["tier"].(map[string]any)["default"]
	if tier != DefaultTier {
		t.Fatalf("spec default tier %v != provider default %q", tier, DefaultTier)
	}
	sc := loadJSON(t, "../../../src/devplat/api/scenarios.json")
	if d := sc["defaults"].(map[string]any)["tier"]; d != DefaultTier {
		t.Fatalf("scenarios.json default tier %v != provider default %q", d, DefaultTier)
	}
}

func TestContractRegionIsReplaceOnly(t *testing.T) {
	var resp resource.SchemaResponse
	(&projectResource{}).Schema(context.Background(), resource.SchemaRequest{}, &resp)
	update := specSchema(t, "ProjectUpdate")["properties"].(map[string]any)
	if _, updatable := update["region"]; updatable {
		t.Skip("region became updatable in the spec: drop RequiresReplace")
	}
	if len(resp.Schema.Attributes["region"].(rschema.StringAttribute).PlanModifiers) == 0 {
		t.Fatal("region is not updatable in the API but the provider does not force replacement")
	}
}
