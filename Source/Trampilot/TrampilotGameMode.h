#pragma once

#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "TrampilotGameMode.generated.h"

/**
 * Default game mode: the player drives a tram on the route section.
 * Works in any level: it adds sun, sky and fog if the level has none, and a route if none is placed.
 */
UCLASS()
class TRAMPILOT_API ATrampilotGameMode : public AGameModeBase
{
	GENERATED_BODY()

public:
	ATrampilotGameMode();

	virtual void StartPlay() override;

private:
	void EnsureEnvironment();
	void EnsureRoute();
};
