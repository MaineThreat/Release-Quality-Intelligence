// Command terraform-provider-devplat is the Terraform provider for the DevPlat demonstration API.
package main

import (
	"context"
	"flag"
	"log"

	"github.com/hashicorp/terraform-plugin-framework/providerserver"

	"github.com/MaineThreat/Release-Quality-Intelligence/terraform-provider-devplat/internal/provider"
)

func main() {
	var debug bool
	flag.BoolVar(&debug, "debug", false, "run with support for debuggers such as delve")
	flag.Parse()
	err := providerserver.Serve(context.Background(), provider.New("dev"), providerserver.ServeOpts{
		Address: "registry.terraform.io/mainethreat/devplat",
		Debug:   debug,
	})
	if err != nil {
		log.Fatal(err)
	}
}
