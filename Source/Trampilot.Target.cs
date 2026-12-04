using UnrealBuildTool;
using System.Collections.Generic;

public class TrampilotTarget : TargetRules
{
	public TrampilotTarget(TargetInfo Target) : base(Target)
	{
		Type = TargetType.Game;
		DefaultBuildSettings = BuildSettingsVersion.Latest;
		IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
		ExtraModuleNames.Add("Trampilot");
	}
}
