#include "TrampilotGameMode.h"

#include "TramHUD.h"
#include "TramPawn.h"
#include "TrampilotRoute.h"
#include "TrampilotTraffic.h"
#include "TrampilotWeather.h"

#include "Components/DirectionalLightComponent.h"
#include "Components/SkyAtmosphereComponent.h"
#include "Components/SkyLightComponent.h"
#include "Engine/DirectionalLight.h"
#include "Engine/ExponentialHeightFog.h"
#include "Engine/SkyLight.h"
#include "EngineUtils.h"

ATrampilotGameMode::ATrampilotGameMode()
{
	DefaultPawnClass = ATramPawn::StaticClass();
	HUDClass = ATramHUD::StaticClass();
}

void ATrampilotGameMode::StartPlay()
{
	EnsureEnvironment();
	EnsureRoute();
	if (!TActorIterator<ATrampilotWeather>(GetWorld()))
	{
		FActorSpawnParameters Params;
		Params.ObjectFlags |= RF_Transient;
		GetWorld()->SpawnActor<ATrampilotWeather>(FVector::ZeroVector, FRotator::ZeroRotator, Params);
	}
	if (!TActorIterator<ATrampilotTraffic>(GetWorld()) && !FParse::Param(FCommandLine::Get(), TEXT("NoTraffic")))
	{
		FActorSpawnParameters Params;
		Params.ObjectFlags |= RF_Transient;
		GetWorld()->SpawnActor<ATrampilotTraffic>(FVector::ZeroVector, FRotator::ZeroRotator, Params);
	}
	Super::StartPlay();
}

void ATrampilotGameMode::EnsureEnvironment()
{
	UWorld* World = GetWorld();
	FActorSpawnParameters Params;
	Params.ObjectFlags |= RF_Transient;

	if (!TActorIterator<ADirectionalLight>(World))
	{
		// Late-morning sun from the south-east.
		ADirectionalLight* Sun = World->SpawnActor<ADirectionalLight>(FVector(0.0, 0.0, 5000.0), FRotator(-42.0, 125.0, 0.0), Params);
		if (UDirectionalLightComponent* Light = Cast<UDirectionalLightComponent>(Sun->GetLightComponent()))
		{
			Light->SetMobility(EComponentMobility::Movable);
			Light->SetIntensity(9.0f);
			Light->SetAtmosphereSunLight(true);
		}
	}
	if (!TActorIterator<ASkyAtmosphere>(World))
	{
		World->SpawnActor<ASkyAtmosphere>(FVector::ZeroVector, FRotator::ZeroRotator, Params);
	}
	if (!TActorIterator<ASkyLight>(World))
	{
		ASkyLight* Sky = World->SpawnActor<ASkyLight>(FVector(0.0, 0.0, 1000.0), FRotator::ZeroRotator, Params);
		if (USkyLightComponent* Light = Sky->GetLightComponent())
		{
			Light->SetMobility(EComponentMobility::Movable);
			Light->SetRealTimeCapture(true);
			Light->RecaptureSky();
		}
	}
	if (!TActorIterator<AExponentialHeightFog>(World))
	{
		World->SpawnActor<AExponentialHeightFog>(FVector::ZeroVector, FRotator::ZeroRotator, Params);
	}
}

void ATrampilotGameMode::EnsureRoute()
{
	if (!TActorIterator<ATrampilotRoute>(GetWorld()))
	{
		FActorSpawnParameters Params;
		Params.ObjectFlags |= RF_Transient;
		GetWorld()->SpawnActor<ATrampilotRoute>(FVector::ZeroVector, FRotator::ZeroRotator, Params);
	}
}
