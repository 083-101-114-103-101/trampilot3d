#include "TramPawn.h"

#include "Trampilot.h"
#include "TrampilotRoute.h"
#include "TrampilotTraffic.h"
#include "TrampilotWeather.h"

#include "Camera/CameraComponent.h"
#include "Dom/JsonObject.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Components/AudioComponent.h"
#include "Components/PointLightComponent.h"
#include "Kismet/GameplayStatics.h"
#include "Sound/SoundBase.h"
#include "Components/SplineComponent.h"
#include "Components/SpotLightComponent.h"
#include "Components/TextRenderComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "EngineUtils.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/SpringArmComponent.h"
#include "InputCoreTypes.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "UObject/ConstructorHelpers.h"
#include "UnrealClient.h"

namespace
{
	enum EModulePart : int32 { PartBody = 0, PartWindows = 1, PartSkirt = 2, NumParts = 3 };

	struct FPartShape
	{
		const TCHAR* Name;
		double LengthInset;   // cm shorter than the module
		double Width;         // cm
		double ZMin, ZMax;    // cm above rail
		FLinearColor Color;
	};

	// VBZ livery: white body, dark window band, blue skirt.
	const FPartShape PartShapes[NumParts] = {
		{ TEXT("Body"),    0.0,  240.0,  35.0, 335.0, FLinearColor(0.86f, 0.87f, 0.89f) },
		{ TEXT("Windows"), 20.0, 242.0, 140.0, 250.0, FLinearColor(0.02f, 0.025f, 0.04f) },
		{ TEXT("Skirt"),   10.0, 242.0,  35.0,  85.0, FLinearColor(0.0f, 0.13f, 0.48f) },
	};

	constexpr double StartBeforeFirstStop = 1500.0;   // cm
}

ATramPawn::ATramPawn()
{
	PrimaryActorTick.bCanEverTick = true;

	SceneRoot = CreateDefaultSubobject<USceneComponent>(TEXT("Root"));
	RootComponent = SceneRoot;

	static ConstructorHelpers::FObjectFinder<UStaticMesh> CubeMesh(TEXT("/Engine/BasicShapes/Cube.Cube"));
	for (int32 Module = 0; Module < NumModules; ++Module)
	{
		for (int32 Part = 0; Part < NumParts; ++Part)
		{
			const FPartShape& Shape = PartShapes[Part];
			UStaticMeshComponent* Mesh = CreateDefaultSubobject<UStaticMeshComponent>(*FString::Printf(TEXT("Module%d_%s"), Module + 1, Shape.Name));
			Mesh->SetupAttachment(SceneRoot);
			Mesh->SetUsingAbsoluteLocation(true);
			Mesh->SetUsingAbsoluteRotation(true);
			Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
			if (CubeMesh.Succeeded())
			{
				Mesh->SetStaticMesh(CubeMesh.Object);
			}
			Mesh->SetRelativeScale3D(FVector((ModuleLength - Shape.LengthInset) / 100.0, Shape.Width / 100.0, (Shape.ZMax - Shape.ZMin) / 100.0));
			ModuleParts.Add(Mesh);
		}

		UStaticMeshComponent* Model = CreateDefaultSubobject<UStaticMeshComponent>(*FString::Printf(TEXT("Module%d_Model"), Module + 1));
		Model->SetupAttachment(SceneRoot);
		Model->SetUsingAbsoluteLocation(true);
		Model->SetUsingAbsoluteRotation(true);
		Model->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		Model->SetVisibility(false);
		ModuleMeshes.Add(Model);
	}

	CabCamera = CreateDefaultSubobject<UCameraComponent>(TEXT("CabCamera"));
	CabCamera->SetupAttachment(SceneRoot);
	// Driver's eye. Inside faces of the body are culled, so only the modelled cab interior is visible.
	CabCamera->SetRelativeLocation(FVector(-110.0, -35.0, 215.0));
	CabCamera->SetFieldOfView(80.0f);
	// The dark cab fills a third of the picture and would make the automatic exposure burn out the street.
	// The metering ignores the darkest 45 % of the picture (the cab) instead of a fixed darkening, so the street
	// keeps its tones by day and at night alike (with only the bias the asphalt still burnt out in the sun).
	CabCamera->PostProcessSettings.bOverride_AutoExposureLowPercent = true;
	CabCamera->PostProcessSettings.AutoExposureLowPercent = 45.0f;
	CabCamera->PostProcessSettings.bOverride_AutoExposureBias = true;
	CabCamera->PostProcessSettings.AutoExposureBias = -0.4f;
	CabCamera->PostProcessBlendWeight = 1.0f;

	ChaseArm = CreateDefaultSubobject<USpringArmComponent>(TEXT("ChaseArm"));
	ChaseArm->SetupAttachment(SceneRoot);
	ChaseArm->SetRelativeLocation(FVector(-1200.0, 0.0, 300.0));
	ChaseArm->SetRelativeRotation(FRotator(-15.0, 0.0, 0.0));
	ChaseArm->TargetArmLength = 2600.0f;
	ChaseArm->bDoCollisionTest = false;
	ChaseArm->bEnableCameraLag = true;
	ChaseArm->CameraLagSpeed = 5.0f;
	ChaseArm->bEnableCameraRotationLag = true;
	ChaseArm->CameraRotationLagSpeed = 3.0f;

	ChaseCamera = CreateDefaultSubobject<UCameraComponent>(TEXT("ChaseCamera"));
	ChaseCamera->SetupAttachment(ChaseArm, USpringArmComponent::SocketName);
	ChaseCamera->SetAutoActivate(false);

	// Two headlights low on the nose, dipped a little.
	for (const double Side : { -72.0, 72.0 })
	{
		USpotLightComponent* Light = CreateDefaultSubobject<USpotLightComponent>(Side < 0.0 ? TEXT("HeadlightLeft") : TEXT("HeadlightRight"));
		Light->SetupAttachment(SceneRoot);
		Light->SetRelativeLocationAndRotation(FVector(25.0, Side, 95.0), FRotator(-3.0, 0.0, 0.0));
		Light->SetIntensityUnits(ELightUnits::Candelas);
		Light->SetIntensity(0.0f);
		Light->SetOuterConeAngle(34.0f);
		Light->SetInnerConeAngle(16.0f);
		Light->SetAttenuationRadius(7000.0f);
		Light->SetUseTemperature(true);
		Light->SetTemperature(4300.0f);
		Light->SetCastShadows(false);
		Light->SetVisibility(false);
		Headlights.Add(Light);
	}

	for (TObjectPtr<UAudioComponent>* Sound : { &MotorSound, &RollSound, &CitySound, &SquealSound, &RainSound, &TrafficSound })
	{
		const TCHAR* Name = Sound == &MotorSound ? TEXT("MotorSound") : Sound == &RollSound ? TEXT("RollSound")
			: Sound == &SquealSound ? TEXT("SquealSound") : Sound == &RainSound ? TEXT("RainSound")
			: Sound == &TrafficSound ? TEXT("TrafficSound") : TEXT("CitySound");
		*Sound = CreateDefaultSubobject<UAudioComponent>(Name);
		(*Sound)->SetupAttachment(SceneRoot);
		(*Sound)->bAutoActivate = false;
		(*Sound)->bAllowSpatialization = false;   // heard from the driver's seat
	}

	// Speed on the middle screen of the desk (the dark dial field of SM_Tram_Cab, see Tools/build-tram.py).
	SpeedDisplay = CreateDefaultSubobject<UTextRenderComponent>(TEXT("SpeedDisplay"));
	SpeedDisplay->SetupAttachment(SceneRoot);
	SpeedDisplay->SetRelativeLocationAndRotation(FVector(-99.6, 0.0, 139.5), FRotator(0.0, 180.0, 0.0));   // readable from the seat
	SpeedDisplay->SetHorizontalAlignment(EHTA_Center);
	SpeedDisplay->SetVerticalAlignment(EVRTA_TextCenter);
	SpeedDisplay->SetWorldSize(6.0f);
	SpeedDisplay->SetTextRenderColor(FColor(235, 235, 225));   // light digits on the dark dial
	SpeedDisplay->SetCastShadow(false);
	SpeedDisplay->SetText(FText::FromString(TEXT("0")));

	// The two outer screens of the desk, turned towards the driver (Tools/build-tram.py, add_cab_interior: the
	// panels run from (2.98, 0.86) to (3.22, 0.30) m and mirrored; in the pawn x = 100 x - 424 cm, y = -100 y):
	// on the left the passenger information (line, next stop, doors, clock), on the right the radio page.
	for (int32 Side = 0; Side < 2; ++Side)
	{
		UTextRenderComponent* Screen = CreateDefaultSubobject<UTextRenderComponent>(Side == 0 ? TEXT("CabScreenLeft") : TEXT("CabScreenRight"));
		Screen->SetupAttachment(SceneRoot);
		const double Y = Side == 0 ? -58.0 : 58.0;
		const double Yaw = Side == 0 ? 157.0 : -157.0;
		const FVector Out = FRotator(0.0, Yaw, 0.0).Vector();
		Screen->SetRelativeLocationAndRotation(FVector(-113.6, Y, Side == 0 ? 134.5 : 139.0) + Out * 1.2, FRotator(0.0, Yaw, 0.0));
		Screen->SetHorizontalAlignment(EHTA_Center);
		Screen->SetVerticalAlignment(EVRTA_TextCenter);
		Screen->SetWorldSize(2.3f);
		Screen->SetTextRenderColor(FColor(225, 230, 235));
		Screen->SetCastShadow(false);
		(Side == 0 ? CabScreenLeft : CabScreenRight) = Screen;
	}
}

void ATramPawn::BeginPlay()
{
	Super::BeginPlay();

	// Use the modelled tram if it has been imported, otherwise the placeholder boxes.
	auto LoadModule = [](const TCHAR* Name)
	{
		const FString Path = FString::Printf(TEXT("/Game/Tram/%s.%s"), Name, Name);
		return LoadObject<UStaticMesh>(nullptr, *Path, nullptr, LOAD_NoWarn | LOAD_Quiet);
	};
	const TArray<FTrainModule>& Train = GetTrain();
	UStaticMesh* CabMesh = Train.Num() > 0 ? LoadModule(*Train[0].Mesh) : nullptr;
	if (CabMesh)
	{
		bUseModel = true;
		for (int32 Module = 0; Module < NumModules; ++Module)
		{
			UStaticMesh* Mesh = Train.IsValidIndex(Module) ? LoadModule(*Train[Module].Mesh) : nullptr;
			ModuleMeshes[Module]->SetStaticMesh(Mesh);
			ModuleMeshes[Module]->SetVisibility(Mesh != nullptr);
		}
		for (UStaticMeshComponent* Part : ModuleParts)
		{
			Part->SetVisibility(false);
		}
		// Central driving position of the Flexity, looking slightly down so the desk frames the view.
		CabCamera->SetRelativeLocationAndRotation(FVector(-255.0, 0.0, 200.0), FRotator(-6.0, 0.0, 0.0));
		CabHome = CabCamera->GetRelativeTransform();
		bCabHome = true;
	}
	else if (UMaterialInterface* Base = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/BasicShapes/BasicShapeMaterial.BasicShapeMaterial")))
	{
		for (int32 Part = 0; Part < NumParts; ++Part)
		{
			UMaterialInstanceDynamic* Material = UMaterialInstanceDynamic::Create(Base, this);
			Material->SetVectorParameterValue(TEXT("Color"), PartShapes[Part].Color);
			Material->SetScalarParameterValue(TEXT("Roughness"), Part == PartWindows ? 0.1f : 0.45f);
			for (int32 Module = 0; Module < NumModules; ++Module)
			{
				ModuleParts[Module * NumParts + Part]->SetMaterial(0, Material);
			}
		}
	}

	LoadSeats();
	if (bUseModel)
	{
		TArray<UStaticMeshComponent*> Modules, Leaves;
		for (UStaticMeshComponent* Module : ModuleMeshes)
		{
			Modules.Add(Module);
		}
		MakeDoorLeaves(this, Modules, Leaves, DoorHome, DoorSlide);
		{
			TArray<UTextRenderComponent*> Signs;
			MakeDestinationSigns(this, Modules, TEXT("17"), DestinationOfTrack(TrackIndex), Signs);
			for (UTextRenderComponent* Sign : Signs)
			{
				DestinationSigns.Add(Sign);
			}
		}
		// Where the pantograph's carbon strips touch the wire: in frost and snow the ice on the wire makes them
		// jump and arc, a blue flash that lights up the street at night (ATramPawn::UpdateArcing).
		for (int32 Module = 0; Module < NumModules; ++Module)
		{
			if (Train.IsValidIndex(Module) && Train[Module].Mesh == TEXT("SM_Tram_ShortPanto"))
			{
				ArcLight = NewObject<UPointLightComponent>(this, TEXT("ArcLight"), RF_Transient);
				ArcLight->SetMobility(EComponentMobility::Movable);
				ArcLight->AttachToComponent(ModuleMeshes[Module], FAttachmentTransformRules::KeepRelativeTransform);
				ArcLight->SetRelativeLocation(FVector(-15.0, 0.0, 566.0));    // the collector head (Tools/build-tram.py)
				ArcLight->SetIntensityUnits(ELightUnits::Unitless);
				ArcLight->SetAttenuationRadius(4000.0f);
				ArcLight->SetSourceRadius(4.0f);
				ArcLight->SetLightColor(FLinearColor(0.62f, 0.75f, 1.0f));
				ArcLight->SetCastShadows(false);
				ArcLight->SetIntensity(0.0f);
				ArcLight->RegisterComponent();
				break;
			}
		}
		// The windscreen wiper: one long arm pivoting at the foot of the glass in the middle, parked along the
		// bottom edge, sweeping up over the driver's side when it rains or snows.
		if (UStaticMesh* Cube = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube")))
		{
			UMaterialInterface* Black = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Tram/MI_TramBlack.MI_TramBlack"), nullptr, LOAD_NoWarn | LOAD_Quiet);
			UMaterialInterface* Rubber = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Tram/MI_TramRubber.MI_TramRubber"), nullptr, LOAD_NoWarn | LOAD_Quiet);
			WiperPivot = NewObject<USceneComponent>(this, TEXT("WiperPivot"), RF_Transient);
			WiperPivot->SetMobility(EComponentMobility::Movable);
			WiperPivot->AttachToComponent(ModuleMeshes[0], FAttachmentTransformRules::KeepRelativeTransform);
			// the glass leans back about 9 degrees (Tools/build-tram.py: 4.20 m at 1.10 m high, 3.95 m at 2.62 m)
			WiperPivot->SetRelativeLocationAndRotation(FVector(WiperX, 5.0, 119.0), FRotator(9.3, 0.0, -WiperParkDeg));
			WiperPivot->RegisterComponent();
			auto Bar = [&](const TCHAR* Name, const FVector& Offset, const FVector& Scale, UMaterialInterface* Material)
			{
				UStaticMeshComponent* Part = NewObject<UStaticMeshComponent>(this, Name, RF_Transient);
				Part->SetStaticMesh(Cube);
				Part->SetMobility(EComponentMobility::Movable);
				Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
				Part->SetCastShadow(false);
				Part->AttachToComponent(WiperPivot, FAttachmentTransformRules::KeepRelativeTransform);
				Part->SetRelativeLocation(Offset);
				Part->SetRelativeScale3D(Scale);
				if (Material)
				{
					Part->SetMaterial(0, Material);
				}
				Part->RegisterComponent();
			};
			// raindrops on the outside of the windscreen, wiped away by the wiper (M_TramRainGlass, Tools/import-tram.py)
			UStaticMesh* Plane = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Plane.Plane"));
			UMaterialInterface* Drops = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Tram/M_TramRainGlass.M_TramRainGlass"), nullptr, LOAD_NoWarn | LOAD_Quiet);
			if (Plane && Drops)
			{
				UStaticMeshComponent* Sheet = NewObject<UStaticMeshComponent>(this, TEXT("RainOnGlass"), RF_Transient);
				Sheet->SetStaticMesh(Plane);
				Sheet->SetMobility(EComponentMobility::Movable);
				Sheet->SetCollisionEnabled(ECollisionEnabled::NoCollision);
				Sheet->SetCastShadow(false);
				Sheet->AttachToComponent(ModuleMeshes[0], FAttachmentTransformRules::KeepRelativeTransform);
				Sheet->SetRelativeLocationAndRotation(FVector(WiperX - 12.5, 0.0, 188.0), FRotator(-90.0 + 9.3, 0.0, 0.0));
				Sheet->SetRelativeScale3D(FVector(1.45, 1.86, 1.0));
				RainDrops = UMaterialInstanceDynamic::Create(Drops, this);
				Sheet->SetMaterial(0, RainDrops);
				Sheet->RegisterComponent();
			}
			Bar(TEXT("WiperArm"), FVector(1.2, 42.0, 0.0), FVector(0.012, 0.84, 0.022), Black);
			Bar(TEXT("WiperBlade"), FVector(0.6, 55.0, 2.2), FVector(0.016, 0.80, 0.014), Rubber);
		}
		// light in the passenger room: one soft lamp per module, without shadows
		for (int32 Module = 1; Module < NumModules; ++Module)
		{
			UPointLightComponent* Light = NewObject<UPointLightComponent>(this, MakeUniqueObjectName(this, UPointLightComponent::StaticClass(), TEXT("RoomLight")), RF_Transient);
			Light->SetMobility(EComponentMobility::Movable);
			Light->AttachToComponent(ModuleMeshes[Module], FAttachmentTransformRules::KeepRelativeTransform);
			Light->SetRelativeLocation(FVector(0.0, 0.0, 250.0));
			Light->SetIntensityUnits(ELightUnits::Unitless);
			Light->SetAttenuationRadius(520.0f);
			Light->SetSourceRadius(60.0f);
			Light->SetSourceLength(500.0f);
			Light->SetLightColor(FLinearColor(1.0f, 0.95f, 0.86f));
			Light->SetCastShadows(false);
			Light->SetIntensity(0.0f);
			Light->SetVisibility(false);
			Light->RegisterComponent();
			RoomLights.Add(Light);
		}
		for (UStaticMeshComponent* Leaf : Leaves)
		{
			DoorLeaves.Add(Leaf);
		}
	}
	StartSound();
	// the digits of the cab display glow by themselves, like a screen
	if (UMaterialInterface* Unlit = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/EngineMaterials/UnlitText.UnlitText")))
	{
		SpeedDisplay->SetTextMaterial(Unlit);
		CabScreenLeft->SetTextMaterial(Unlit);
		CabScreenRight->SetTextMaterial(Unlit);
	}
	for (TActorIterator<ATrampilotRoute> It(GetWorld()); It; ++It)
	{
		Route = *It;
		break;
	}
	if (!Route.IsValid())
	{
		Route = GetWorld()->SpawnActor<ATrampilotRoute>();
	}
	if (Route.IsValid() && !Route->IsBuilt())
	{
		Route->Build();
	}
	if (!Route.IsValid() || Route->GetNumTracks() == 0)
	{
		UE_LOG(LogTrampilot, Error, TEXT("TramPawn: no route available, the tram cannot be placed."));
		AddMessage(TEXT("Route data missing - see the Output Log."), true);
		return;
	}

	// Test switches: -TramTrack=1 starts on the other track, -TramStart=350 starts 350 m along it.
	int32 StartTrack = 0;
	FParse::Value(FCommandLine::Get(), TEXT("TramTrack="), StartTrack);
	StartTrack = FMath::Clamp(StartTrack, 0, Route->GetNumTracks() - 1);
	double StartDistance = Route->GetStopDistance(StartTrack, 0) - StartBeforeFirstStop;
	float StartMetres = 0.0f;
	if (FParse::Value(FCommandLine::Get(), TEXT("TramStart="), StartMetres))
	{
		StartDistance = StartMetres * 100.0;
	}
	PlaceOnTrack(StartTrack, StartDistance);
	// -ChaseCam starts behind the tram, -FrontCam in front of it.
	if (FParse::Param(FCommandLine::Get(), TEXT("ChaseCam")))
	{
		SetCameraMode(1);
	}
	else if (FParse::Param(FCommandLine::Get(), TEXT("FrontCam")))
	{
		SetCameraMode(2);
	}
	// -StreetCam=-70 stands on the pavement to the right of the tram at eye height and looks 70 degrees to the
	// left of the driving direction: the view of someone on foot, for judging facades.
	float StreetYaw = 0.0f;
	if (FParse::Value(FCommandLine::Get(), TEXT("StreetCam="), StreetYaw))
	{
		SetCameraMode(3);
		ChaseArm->SetRelativeLocationAndRotation(FVector(600.0, 420.0, 170.0), FRotator(6.0, StreetYaw, 0.0));
		ChaseArm->TargetArmLength = 0.0f;
	}
	// -OpenDoors starts with the doors open (to check the passengers boarding without pressing a key)
	if (FParse::Value(FCommandLine::Get(), TEXT("Shot="), ShotFile))
	{
		float After = 25.0f;
		FParse::Value(FCommandLine::Get(), TEXT("ShotAfter="), After);
		ShotAt = GetGameTime() + After;
		float Every = 0.0f;
		FParse::Value(FCommandLine::Get(), TEXT("ShotEvery="), Every);
		ShotEvery = Every;
		NextSeriesShot = GetGameTime() + Every;
	}
	bAutoDrive = FParse::Param(FCommandLine::Get(), TEXT("AutoDrive"));
	// -ViewCam=x,y,z,pitch,yaw puts the camera anywhere relative to the tram (cm, degrees; x forward from the
	// tram's reference point, y right), for judging the tram itself from outside.
	FString ViewCam;
	if (FParse::Value(FCommandLine::Get(), TEXT("ViewCam="), ViewCam, false))
	{
		TArray<FString> Parts;
		ViewCam.ParseIntoArray(Parts, TEXT(","));
		if (Parts.Num() == 5)
		{
			SetCameraMode(3);
			ChaseArm->SetRelativeLocationAndRotation(FVector(FCString::Atod(*Parts[0]), FCString::Atod(*Parts[1]), FCString::Atod(*Parts[2])),
				FRotator(FCString::Atod(*Parts[3]), FCString::Atod(*Parts[4]), 0.0));
			ChaseArm->TargetArmLength = 0.0f;
			// a still: the tram holds on full service brake, or on a gradient it rolls away and swings a camera
			// set far from it (a like-for-like view a kilometre off) into the houses
			if (!bAutoDrive)
			{
				Controller = -1.0f;
			}
		}
	}
	AddMessage(FString::Printf(TEXT("Shift start. Drive to %s and stop at the white line, then open the doors (O)."), *GetNextStopName()));
}

void ATramPawn::SetCameraMode(int32 Mode)
{
	CameraMode = Mode;
	const bool bCab = Mode == 0;
	CabCamera->SetActive(bCab);
	ChaseCamera->SetActive(!bCab);
	if (Mode == 1)
	{
		// Behind and above the tram.
		ChaseArm->SetRelativeLocationAndRotation(FVector(-1200.0, 0.0, 300.0), FRotator(-15.0, 0.0, 0.0));
		ChaseArm->TargetArmLength = 2600.0f;
	}
	else if (Mode == 2)
	{
		// In front of the tram on the kerb side, looking back at it.
		ChaseArm->SetRelativeLocationAndRotation(FVector(-350.0, 0.0, 190.0), FRotator(-4.0, -152.0, 0.0));
		ChaseArm->TargetArmLength = 1500.0f;
	}
}

void ATramPawn::PlaceOnTrack(int32 NewTrack, double NewDistance)
{
	TrackIndex = NewTrack;
	const double MinDistance = GetTramLength();
	Distance = FMath::Clamp(NewDistance, MinDistance, FMath::Max(MinDistance, TrackLength() - 100.0));
	Speed = 0.0;
	Controller = 0.0f;
	bEmergency = false;
	bDoorsOpen = false;
	bStopServed = false;
	bAtLineEnd = false;
	// The next stop is the first one that is not already behind the tram.
	NextStop = 0;
	while (HasNextStop() && GetDistanceToNextStop() < -StopTolerance)
	{
		++NextStop;
	}
	UpdateBody();
}

double ATramPawn::TrackLength() const
{
	const USplineComponent* Spline = Route.IsValid() ? Route->GetTrackSpline(TrackIndex) : nullptr;
	return Spline ? Spline->GetSplineLength() : 0.0;
}

double ATramPawn::CurrentStopDistance() const
{
	return Route.IsValid() ? Route->GetStopDistance(TrackIndex, NextStop) : 0.0;
}

bool ATramPawn::HasNextStop() const
{
	return Route.IsValid() && NextStop < Route->GetNumStops(TrackIndex);
}

FString ATramPawn::GetNextStopName() const
{
	const FRouteTrack* Track = Route.IsValid() ? Route->GetTrack(TrackIndex) : nullptr;
	return (Track && Track->Stops.IsValidIndex(NextStop)) ? Track->Stops[NextStop].Name : FString();
}

double ATramPawn::GetDistanceToNextStop() const
{
	return HasNextStop() ? (CurrentStopDistance() - Distance) / 100.0 : 0.0;
}

FString ATramPawn::GetDestinationName() const
{
	const FRouteTrack* Track = Route.IsValid() ? Route->GetTrack(TrackIndex) : nullptr;
	return (Track && Track->Stops.Num() > 0) ? Track->Stops.Last().Name : FString();
}

FString ATramPawn::GetLineName() const
{
	const FRouteTrack* Track = Route.IsValid() ? Route->GetTrack(TrackIndex) : nullptr;
	return Track ? Track->Line : FString();
}

double ATramPawn::GetGameTime() const
{
	return GetWorld() ? GetWorld()->GetTimeSeconds() : 0.0;
}

void ATramPawn::AddMessage(const FString& Text, bool bWarning)
{
	Messages.Add({ Text, GetGameTime(), bWarning });
	if (Messages.Num() > 8)
	{
		Messages.RemoveAt(0);
	}
	UE_LOG(LogTrampilot, Log, TEXT("[Tram] %s"), *Text);
}

void ATramPawn::Penalise(int32 Points, const FString& Reason)
{
	Score = FMath::Max(0, Score - Points);
	if (!Reason.IsEmpty())
	{
		AddMessage(FString::Printf(TEXT("%s (-%d)"), *Reason, Points), true);
	}
}

void ATramPawn::Tick(float DeltaSeconds)
{
	Super::Tick(DeltaSeconds);
	if (!Route.IsValid() || Route->GetNumTracks() == 0)
	{
		return;
	}
	const float Dt = FMath::Min(DeltaSeconds, 0.1f);
	// -OpenDoors opens the doors three seconds after the start (to check the passengers without pressing a key)
	if (!bDoorsOpen && Speed < 0.01 && GetGameTime() > 3.0 && GetGameTime() < 3.5 && FParse::Param(FCommandLine::Get(), TEXT("OpenDoors")))
	{
		bDoorsOpen = true;
	}
	// -ProfileGPU: one GPU profile into the log two seconds before the picture (what the frame's time goes on)
	if (ShotAt >= 0.0 && !bProfiled && GetGameTime() >= ShotAt - 2.0 && FParse::Param(FCommandLine::Get(), TEXT("ProfileGPU")))
	{
		bProfiled = true;
		if (APlayerController* PC = Cast<APlayerController>(GetController()))
		{
			PC->ConsoleCommand(TEXT("ProfileGPU"));
		}
	}
	if (ShotAt >= 0.0 && GetGameTime() >= ShotAt - 10.0)
	{
		// the frame rate of the ten seconds before the picture goes into the log
		++ShotFrames;
		ShotSeconds += DeltaSeconds;
	}
	if (ShotAt >= 0.0 && ShotEvery > 0.0 && GetGameTime() >= NextSeriesShot && GetGameTime() < ShotAt - 1.0)
	{
		NextSeriesShot += ShotEvery;
		FScreenshotRequest::RequestScreenshot(FPaths::GetBaseFilename(ShotFile, false) + FString::Printf(TEXT("_%02d.png"), ++SeriesShots), false, false);
		UE_LOG(LogTrampilot, Display, TEXT("Check: picture %d at %.0f m, %.0f km/h, %+.2f m/s2, slope %+.0f per mille, curve %.0f m, %d aboard, next stop %s in %.0f m, score %d"),
			SeriesShots, Distance / 100.0, GetSpeedKmh(), Acceleration, GetGradePermille(), FMath::Min(CurveRadius, 9999.0), Passengers, *GetNextStopName(), GetDistanceToNextStop(), Score);
	}
	if (ShotAt >= 0.0 && GetGameTime() >= ShotAt)
	{
		UE_LOG(LogTrampilot, Display, TEXT("Check: %.1f frames a second over the last %.0f seconds"), ShotFrames / FMath::Max(ShotSeconds, 0.001), ShotSeconds);
		FScreenshotRequest::RequestScreenshot(ShotFile, false, false);
		ShotAt = -1.0;
		QuitAt = GetGameTime() + 2.0;
	}
	if (QuitAt >= 0.0 && GetGameTime() >= QuitAt)
	{
		QuitAt = -1.0;
		FPlatformMisc::RequestExit(false);
	}
	HandleInput(Dt);
	UpdateMotion(Dt);
	UpdateStops();
	UpdateBody();
	UpdateLights();
	UpdateSound(Dt);
	UpdateCabSway(Dt);
	UpdateWiper(Dt);
	UpdateArcing(Dt);
	UpdateCabScreens(Dt);
	// The door edges have sensors: someone stepping into a closing door makes it open again (the passengers
	// still on their way to it), and only once they are clear does it shut.
	if (!bDoorsOpen && DoorOpen > 0.05f && Traffic.IsValid() && Traffic->GetPeopleBoarding() > 0)
	{
		DoorOpen = FMath::Min(1.0f, DoorOpen + Dt * 1.5f);
		if (GetGameTime() - LastDoorSensor > 4.0)
		{
			LastDoorSensor = GetGameTime();
			AddMessage(TEXT("Door sensor: someone in the doorway. The door opens again."), true);
		}
		TArray<UStaticMeshComponent*> Leaves;
		for (UStaticMeshComponent* Leaf : DoorLeaves)
		{
			Leaves.Add(Leaf);
		}
		SetDoorLeaves(Leaves, DoorHome, DoorSlide, DoorOpen);
	}
	// the doors take two seconds to open or shut
	const float WantedDoors = bDoorsOpen ? 1.0f : 0.0f;
	if (DoorOpen != WantedDoors)
	{
		DoorOpen = FMath::FInterpConstantTo(DoorOpen, WantedDoors, Dt, 0.5f);
		TArray<UStaticMeshComponent*> Leaves;
		for (UStaticMeshComponent* Leaf : DoorLeaves)
		{
			Leaves.Add(Leaf);
		}
		SetDoorLeaves(Leaves, DoorHome, DoorSlide, DoorOpen);
	}
}

void ATramPawn::StartSound()
{
	if (FParse::Param(FCommandLine::Get(), TEXT("NoSound")))
	{
		return;
	}
	auto Load = [](const TCHAR* Name)
	{
		return LoadObject<USoundBase>(nullptr, *FString::Printf(TEXT("/Game/Sound/%s.%s"), Name, Name), nullptr, LOAD_NoWarn | LOAD_Quiet);
	};
	BellSound = Load(TEXT("tram_bell"));
	BrakeSound = Load(TEXT("tram_brake"));
	ChimeSound = Load(TEXT("door_chime"));
	DoorSound = Load(TEXT("door_move"));
	USoundBase* Motor = Load(TEXT("tram_motor"));
	USoundBase* Roll = Load(TEXT("tram_roll"));
	USoundBase* City = Load(TEXT("city"));
	if (!Motor || !Roll)
	{
		UE_LOG(LogTrampilot, Display, TEXT("Sound: /Game/Sound is empty - run Tools/build-sounds.py and Tools/import-sounds.py"));
		return;
	}
	bSound = true;
	MotorSound->SetSound(Motor);
	MotorSound->SetVolumeMultiplier(0.001f);
	MotorSound->Play();
	RollSound->SetSound(Roll);
	RollSound->SetVolumeMultiplier(0.001f);
	RollSound->Play();
	if (USoundBase* Squeal = Load(TEXT("tram_squeal")))
	{
		SquealSound->SetSound(Squeal);
		SquealSound->SetVolumeMultiplier(0.001f);
		SquealSound->Play();
	}
	if (USoundBase* Cars = Load(TEXT("traffic")))
	{
		TrafficSound->SetSound(Cars);
		TrafficSound->SetVolumeMultiplier(0.001f);
		TrafficSound->Play();
	}
	if (USoundBase* Rain = Load(TEXT("rain_roof")))
	{
		RainSound->SetSound(Rain);
		RainSound->SetVolumeMultiplier(0.001f);
		RainSound->Play();
	}
	if (City)
	{
		CitySound->SetSound(City);
		CitySound->SetVolumeMultiplier(0.35f);
		CitySound->Play();
	}
	UE_LOG(LogTrampilot, Display, TEXT("Sound: motor, rolling noise and city playing"));
}

void ATramPawn::PlayOnce(USoundBase* Sound, float Volume)
{
	if (bSound && Sound)
	{
		UGameplayStatics::PlaySound2D(this, Sound, Volume);
	}
}

void ATramPawn::UpdateSound(float DeltaSeconds)
{
	if (!bSound)
	{
		return;
	}
	// Motors: heard when they pull or brake electrically; their pitch rises with the speed.
	const bool bMoving = Speed > 0.15;
	const float Effort = (bMoving || Controller > 0.0f) ? FMath::Abs(Controller) : 0.0f;
	const float MotorTarget = bMoving ? 0.10f + 0.50f * Effort : 0.35f * FMath::Max(0.0f, Controller);
	MotorLevel = FMath::FInterpTo(MotorLevel, MotorTarget, DeltaSeconds, 3.0f);
	MotorSound->SetVolumeMultiplier(FMath::Max(0.001f, MotorLevel));
	MotorSound->SetPitchMultiplier(0.55f + float(Speed) / 18.0f * 1.5f);
	// Wheels on the rail: louder and higher the faster the tram runs.
	RollLevel = FMath::FInterpTo(RollLevel, FMath::Clamp(float(Speed) / 13.0f, 0.0f, 1.0f) * 0.75f, DeltaSeconds, 4.0f);
	// a worn stretch roars more, and each joint under the cab knocks through
	RollSound->SetVolumeMultiplier(FMath::Max(0.001f, RollLevel * (0.75f + 0.3f * float(TrackRough)) + float(Knock) * 0.35f));
	RollSound->SetPitchMultiplier(0.65f + float(Speed) / 18.0f * 0.7f);
	// Flanges squeal through tight curves (under about 60 m radius), more the faster and the tighter, and more
	// on dry rails than on wet ones.
	{
		const double Wet = Weather.IsValid() ? Weather->GetWetness() : 0.0;
		const double Tight = FMath::Clamp((60.0 - CurveRadius) / 40.0, 0.0, 1.0);
		const float Target = float(Tight * FMath::Clamp((Speed - 1.0) / 5.0, 0.0, 1.0) * (1.0 - 0.7 * Wet)) * 0.45f;
		SquealLevel = FMath::FInterpTo(SquealLevel, Target, DeltaSeconds, 2.5f);
		SquealSound->SetVolumeMultiplier(FMath::Max(0.001f, SquealLevel));
		SquealSound->SetPitchMultiplier(0.9f + float(Speed) / 18.0f * 0.25f);
	}
	// Cars going by outside, through the cab's walls: louder the nearer and faster, hissing on a wet road.
	if (TrafficSound->IsPlaying() && Traffic.IsValid())
	{
		const double Wet = Weather.IsValid() ? Weather->GetWetness() : 0.0;
		const float Target = float(Traffic->GetCarNoise(GetActorLocation()) * 0.35);
		TrafficLevel = FMath::FInterpTo(TrafficLevel, Target, DeltaSeconds, 3.0f);
		TrafficSound->SetVolumeMultiplier(FMath::Max(0.001f, TrafficLevel * float(1.0 + 0.4 * Wet)));
		TrafficSound->SetPitchMultiplier(float(0.9 + 0.35 * Wet));
	}
	// Rain on the roof and the glass: louder the harder it rains (snow falls silently).
	if (RainSound->IsPlaying())
	{
		const double Wet = Weather.IsValid() ? Weather->GetWetness() : 0.0;
		const double Snowing = Weather.IsValid() && Weather->GetSnowCover() > 0.05 ? 1.0 : 0.0;
		RainSound->SetVolumeMultiplier(FMath::Max(0.001f, float(Wet * (1.0 - Snowing)) * 0.5f));
	}
	// Coming to a stand: the brakes hold with a sigh.
	if (SoundSpeed > 0.05 && Speed <= 0.05)
	{
		PlayOnce(BrakeSound, bEmergency ? 1.0f : 0.6f);
	}
	SoundSpeed = Speed;
}

void ATramPawn::UpdateLights()
{
	if (!Weather.IsValid())
	{
		for (TActorIterator<ATrampilotWeather> It(GetWorld()); It; ++It)
		{
			Weather = *It;
			break;
		}
	}
	// Headlights come on at dusk. Their level is relative to the level's sun, which is not in physical units.
	const int32 Shown = FMath::RoundToInt32(FMath::Abs(GetSpeedKmh()));
	if (Shown != ShownSpeed)
	{
		ShownSpeed = Shown;
		SpeedDisplay->SetText(FText::AsNumber(Shown));
	}
	SpeedDisplay->SetVisibility(bUseModel);
	const float Night = Weather.IsValid() ? Weather->GetNight() : 0.0f;
	const float On = FMath::SmoothStep(0.15f, 0.4f, Night);
	for (USpotLightComponent* Light : Headlights)
	{
		Light->SetIntensity(240.0f * On);
		Light->SetVisibility(On > 0.01f);
	}
	for (UPointLightComponent* Light : RoomLights)
	{
		Light->SetIntensity(80.0f * On);      // the saloon glows through the windows at night
		Light->SetVisibility(On > 0.01f);
	}
}

void ATramPawn::SignalPassedAtStop()
{
	Penalise(15, TEXT("Passed a tram signal at stop"));
}

namespace
{
	/** Speed limit through a curve of this radius (m): about 1 m/s^2 sideways, rounded down to 5 km/h, as the
	 *  limits VBZ signs on curves (a 25 m curve 15 km/h, 60 m 25 km/h, 150 m 40 km/h). */
	double CurveLimitKmh(double Radius, double LineLimit)
	{
		if (Radius >= 400.0)
		{
			return LineLimit;
		}
		const double Raw = 3.6 * FMath::Sqrt(1.0 * FMath::Max(Radius, 10.0));
		return FMath::Clamp(FMath::FloorToDouble(Raw / 5.0) * 5.0, 15.0, LineLimit);
	}
}

static double RadiusAt(const USplineComponent* Spline, double DistanceCm)
{
	const double Length = Spline->GetSplineLength();
	const FVector D0 = Spline->GetDirectionAtDistanceAlongSpline(FMath::Clamp(DistanceCm - 400.0, 0.0, Length), ESplineCoordinateSpace::World);
	const FVector D1 = Spline->GetDirectionAtDistanceAlongSpline(FMath::Clamp(DistanceCm + 400.0, 0.0, Length), ESplineCoordinateSpace::World);
	const double Turn = FMath::Acos(FMath::Clamp(D0.X * D1.X + D0.Y * D1.Y, -1.0, 1.0));
	return Turn > 1.0e-4 ? 8.0 / Turn : 1.0e6;
}

double ATramPawn::GetSpeedLimitKmh() const
{
	const USplineComponent* Spline = Route.IsValid() ? Route->GetTrackSpline(TrackIndex) : nullptr;
	double Limit = LineSpeedLimitKmh;
	if (!Spline)
	{
		return Limit;
	}
	// every 2 m: at 5 m a sharp spot between two samples slipped through, and the sideways-force check (which
	// measures the curve where the tram is) then penalised a driver who kept to the limit shown
	for (double At = Distance - GetTramLength(); At <= Distance + 1.0; At += 200.0)
	{
		Limit = FMath::Min(Limit, CurveLimitKmh(RadiusAt(Spline, At), LineSpeedLimitKmh));
	}
	return Limit;
}

double ATramPawn::GetNextSpeedLimitKmh(double& OutDistanceM) const
{
	OutDistanceM = 0.0;
	const USplineComponent* Spline = Route.IsValid() ? Route->GetTrackSpline(TrackIndex) : nullptr;
	double Lowest = GetSpeedLimitKmh();
	if (!Spline)
	{
		return Lowest;
	}
	for (double Ahead = 200.0; Ahead <= 15000.0; Ahead += 200.0)
	{
		const double Limit = CurveLimitKmh(RadiusAt(Spline, Distance + Ahead), LineSpeedLimitKmh);
		if (Limit < Lowest)
		{
			Lowest = Limit;
			OutDistanceM = Ahead / 100.0;
		}
	}
	return Lowest;
}

void ATramPawn::UpdateCabScreens(float DeltaSeconds)
{
	CabScreenLeft->SetVisibility(bUseModel);
	CabScreenRight->SetVisibility(bUseModel);
	ScreenRefresh -= DeltaSeconds;
	if (!bUseModel || ScreenRefresh > 0.0)
	{
		return;
	}
	ScreenRefresh = 0.5;
	const FString Clock = Weather.IsValid() ? Weather->GetClockText() : FString();
	const FString Next = HasNextStop()
		? FString::Printf(TEXT("Next: %s  %.0f m"), *GetNextStopName(), FMath::Max(0.0, GetDistanceToNextStop()))
		: FString(TEXT("End of the line"));
	CabScreenLeft->SetText(FText::FromString(FString::Printf(TEXT("%s  %s\n%s\nDoors %s   %d aboard   %s"),
		*GetLineName(), *DestinationOfTrack(TrackIndex), *Next, bDoorsOpen ? TEXT("open") : TEXT("closed"), Passengers, *Clock)));
	CabScreenRight->SetText(FText::FromString(FString::Printf(TEXT("Radio: control room\nLine %.0f V   %s\nEnergy %.1f kWh, back %.1f"),
		LineVoltage, bSanding ? TEXT("SAND") : bSliding ? TEXT("SLIP") : TEXT("grip ok"), GetEnergyUsedKWh(), GetEnergyFedBackKWh())));
}

void ATramPawn::UpdateArcing(float DeltaSeconds)
{
	// Arcs only while the motors draw current, on an iced wire: in snow, or wet weather in the cold months.
	if (!ArcLight)
	{
		return;
	}
	const double Snow = Weather.IsValid() ? Weather->GetSnowCover() : 0.0;
	const double Wet = Weather.IsValid() ? Weather->GetWetness() : 0.0;
	const int32 Day = Weather.IsValid() ? Weather->GetDayOfYear() : 180;
	const bool bCold = Snow > 0.05 || (Wet > 0.3 && (Day < 60 || Day > 330));
	const bool bDrawing = DriveEffort > 0.15 && Speed > 1.5;
	ArcTime -= DeltaSeconds;
	if (ArcTime <= 0.0 && bCold && bDrawing && FMath::FRand() < DeltaSeconds * 0.6)
	{
		ArcTime = FMath::FRandRange(0.06, 0.22);            // one jump of the strips off the wire
	}
	static const bool bArcTest = FParse::Param(FCommandLine::Get(), TEXT("ArcTest"));    // keeps the arc burning, for checks
	if (bArcTest)
	{
		ArcTime = 1.0;
	}
	const double Night = Weather.IsValid() ? Weather->GetNight() : 0.0;
	const float Flash = ArcTime > 0.0 ? FMath::FRandRange(0.3f, 1.0f) * float(FMath::Lerp(30000.0, 400000.0, Night)) : 0.0f;
	ArcLight->SetIntensity(Flash);
	ArcLight->SetVisibility(Flash > 0.0f);
}

void ATramPawn::UpdateWiper(float DeltaSeconds)
{
	// Intermittent in drizzle, normal in rain, fast in a downpour or snow; a sweep that has begun is finished.
	if (!WiperPivot)
	{
		return;
	}
	const double Wet = Weather.IsValid() ? Weather->GetWetness() : 0.0;
	const double Snow = Weather.IsValid() && Weather->GetSnowCover() > 0.05 && Wet > 0.0 ? 1.0 : 0.0;
	double Rate = 0.0;                       // sweeps a second
	if (Wet > 0.6 || Snow > 0.0)
	{
		Rate = 0.85;
	}
	else if (Wet > 0.2)
	{
		Rate = 0.55;
	}
	else if (Wet > 0.03)
	{
		Rate = FMath::Fmod(GetGameTime(), 6.0) < 1.6 ? 0.55 : 0.0;     // one sweep every six seconds
	}
	if (Rate > 0.0 || WiperPhase > 0.0)
	{
		WiperPhase += FMath::Max(Rate, 0.55) * DeltaSeconds;
		if (WiperPhase >= 1.0)
		{
			WiperPhase = Rate > 0.0 ? FMath::Fmod(WiperPhase, 1.0) : 0.0;
		}
	}
	// the drops gather while the wiper rests and are cleared each time it passes (at the top and back down)
	DropAge += DeltaSeconds;
	if (WiperPhase > 0.0 && (FMath::Fmod(WiperPhase + 0.5, 0.5) < FMath::Max(Rate, 0.55) * DeltaSeconds * 1.01))
	{
		DropAge = 0.0;
	}
	if (RainDrops)
	{
		RainDrops->SetScalarParameterValue(TEXT("Age"), float(FMath::Min(DropAge, 30.0)));
		RainDrops->SetScalarParameterValue(TEXT("Wet"), float(FMath::Max(Wet, Snow * 0.6)));
	}
	const double Swing = 0.5 - 0.5 * FMath::Cos(WiperPhase * 2.0 * PI);
	WiperPivot->SetRelativeRotation(FRotator(9.3, 0.0, -(WiperParkDeg + WiperSweepDeg * Swing)));   // a negative roll lifts the arm
}

void ATramPawn::UpdateCabSway(float DeltaSeconds)
{
	// The driver's view rides on the body: it leans out of curves, dips forward when braking, sits back when
	// pulling away, and trembles a little over the rail joints and switches, more the faster the tram goes.
	if (!bCabHome || !CabCamera)
	{
		return;
	}
	const double Lateral = Speed * Speed / FMath::Max(CurveRadius, 10.0) * CurveSign;
	const double Time = GetGameTime();
	// The state of the track changes along the line: newly laid stretches run smooth, older ones rough (from the
	// distance, the same on every run), and the curves always rattle more.
	const double Metres = Distance / 100.0;
	const double Wear = 0.55 + 0.35 * FMath::Sin(Metres / 61.0 + TrackIndex * 2.1) + 0.25 * FMath::Sin(Metres / 23.0 + 1.3);
	const double Rough = FMath::Clamp(Wear, 0.25, 1.4) * (1.0 + 0.6 * FMath::Clamp((80.0 - CurveRadius) / 60.0, 0.0, 1.0));
	TrackRough = Rough;
	const double Shake = FMath::Min(Speed / 16.0, 1.0) * Rough;
	// Welds and insulated joints every 20-30 m knock twice as the two axles of the cab's bogie pass over them.
	const double JointSpacing = 24.0;
	const double Along = Metres + 7.0 * FMath::Sin(FMath::Floor(Metres / JointSpacing) * 1.7);
	const int32 Joint = FMath::FloorToInt32(Along / JointSpacing);
	if (Joint != LastJoint && Speed > 1.0)
	{
		Knock = FMath::Min(1.0, Speed / 12.0) * Rough;
		SecondAxleAt = Metres + 1.8;                       // the second axle of the bogie, 1.8 m behind
	}
	LastJoint = Joint;
	if (SecondAxleAt > 0.0 && Metres >= SecondAxleAt)
	{
		Knock = FMath::Max(Knock, FMath::Min(1.0, Speed / 12.0) * Rough * 0.8);
		SecondAxleAt = -1.0;
	}
	Knock *= FMath::Exp(-DeltaSeconds * 14.0);
	if (WspActive > 0.0)
	{
		// the slide protection's pulsing, felt through the floor
		WspActive -= DeltaSeconds;
		Knock = FMath::Max(Knock, 0.25 * (0.5 + 0.5 * FMath::Sin(WspPhase * 2.0 * PI)));
	}
	const double WantedRoll = FMath::Clamp(-Lateral * 0.9, -2.0, 2.0)
		+ Shake * (0.10 * FMath::Sin(Time * 7.3) + 0.06 * FMath::Sin(Time * 13.1 + 1.0));
	const double WantedPitch = FMath::Clamp(-Acceleration * 0.55, -1.2, 1.2)
		+ Shake * 0.05 * FMath::Sin(Time * 9.7 + 2.0) + Knock * 0.12;
	const double WantedLift = Shake * (0.35 * FMath::Sin(Time * 11.0) + 0.2 * FMath::Sin(Time * 17.3 + 0.5))
		- Knock * 0.9 * FMath::Cos(Time * 55.0);
	// the body follows on its springs, not at once
	const double Follow = 1.0 - FMath::Exp(-DeltaSeconds * 3.0);
	CabRoll += (WantedRoll - CabRoll) * Follow;
	CabPitch += (WantedPitch - CabPitch) * Follow;
	FTransform Pose = CabHome;
	Pose.SetRotation((FRotator(CabPitch, 0.0, CabRoll).Quaternion() * CabHome.GetRotation()));
	Pose.AddToTranslation(FVector(0.0, 0.0, WantedLift));
	CabCamera->SetRelativeTransform(Pose);
}

void ATramPawn::StartSanding()
{
	if (SandLeft > 0.0 && Speed > 0.1)
	{
		bSanding = true;
		SandTime = 3.0;
	}
}

void ATramPawn::AutoDrive(float DeltaSeconds)
{
	// A careful driver: 32 km/h, brakes in good time for the next stop, keeps the doors open for a quarter of a minute.
	if (bDoorsOpen)
	{
		Controller = 0.0f;
		AutoTimer += DeltaSeconds;
		const bool bStillBoarding = Traffic.IsValid() && Traffic->GetPeopleBoarding() > 0 && AutoTimer < 45.0;
		if (AutoTimer > 15.0 && !bStillBoarding)
		{
			ToggleDoors();
			AutoHold = 3.0;      // the doors shut before the tram moves
		}
		return;
	}
	if (AutoHold > 0.0)
	{
		AutoHold -= DeltaSeconds;
		Controller = 0.0f;
		return;
	}
	const double ToStop = HasNextStop() ? GetDistanceToNextStop() : 1.0e9;
	const bool bAtMark = FMath::Abs(ToStop) < 1.2 || (ToStop < 0.0 && ToStop > -3.0);   // a little past: open anyway
	if (HasNextStop() && !bStopServed && bAtMark && Speed < 0.05)
	{
		// hold the brake while the door release waits for standstill: on the slope into Laubiweg a released
		// brake let it roll off the mark again and again
		Controller = -0.5f;
		AutoTimer = 0.0;
		ToggleDoors();
		return;
	}
	double Wanted = 32.0 / 3.6;
	{
		// keep to the limits: the one here, and brake in time for a lower one ahead
		double Ahead = 0.0;
		const double Next = GetNextSpeedLimitKmh(Ahead) / 3.6;
		// 2 km/h under the limit: coming out of the tight curves of the city centre (20-30 m round Sihlquai and
		// Walchebrücke) it overshot by a few km/h with only half a km/h in hand
		Wanted = FMath::Min(Wanted, GetSpeedLimitKmh() / 3.6 - 2.0 / 3.6);
		Wanted = FMath::Min(Wanted, FMath::Sqrt(Next * Next + 2.0 * 0.5 * FMath::Max(0.0, Ahead - 8.0)) - 2.0 / 3.6);
	}
	double Room = FMath::Min(ToStop - 0.4, (TrackLength() - Distance) / 100.0 - 4.0);
	// a signal at stop is a place to stop at as well, three metres before it
	if (!Traffic.IsValid())
	{
		for (TActorIterator<ATrampilotTraffic> It(GetWorld()); It; ++It)
		{
			Traffic = *It;
			break;
		}
	}
	double ToSignal = 0.0;
	bool bSignalStop = false;
	if (Traffic.IsValid() && Traffic->GetNextTramSignal(TrackIndex, Distance, ToSignal, bSignalStop) && bSignalStop)
	{
		Room = FMath::Min(Room, ToSignal / 100.0 - 3.0);
	}
	// a careful driver plans the stop with what the rails will take today
	const double PlanDecel = FMath::Clamp(CurrentGrip * 9.81 * 0.55, 0.35, 0.8);
	Wanted = FMath::Min(Wanted, FMath::Sqrt(2.0 * PlanDecel * FMath::Max(0.0, Room)));
	if (Room < 0.6)
	{
		Wanted = Room > 0.05 ? 0.5 : 0.0;       // creep up to the mark
	}
	Controller = FMath::Clamp(float((Wanted - Speed) * 0.9), -1.0f, 1.0f);
	// on slippery rails a careful driver feeds the power in gently
	const double Wet = Weather.IsValid() ? Weather->GetWetness() : 0.0;
	Controller = FMath::Clamp(Controller, -1.0f, float(1.0 - 0.45 * Wet));
	if (Wanted <= 0.0 && Speed < 0.3)
	{
		Controller = -0.5f;
	}
}

void ATramPawn::HandleInput(float DeltaSeconds)
{
	if (bAutoDrive)
	{
		AutoDrive(DeltaSeconds);
		return;
	}
	APlayerController* PC = Cast<APlayerController>(GetController());
	if (!PC)
	{
		return;
	}

	const bool bUp = PC->IsInputKeyDown(EKeys::W) || PC->IsInputKeyDown(EKeys::Up);
	const bool bDown = PC->IsInputKeyDown(EKeys::S) || PC->IsInputKeyDown(EKeys::Down);
	if (!bUp && !bDown)
	{
		bControllerDetent = false;
	}
	else if (!bControllerDetent && bUp != bDown)
	{
		const float Previous = Controller;
		Controller = FMath::Clamp(Controller + (bUp ? 1.0f : -1.0f) * ControllerRate * DeltaSeconds, -1.0f, 1.0f);
		if ((Previous < 0.0f && Controller >= 0.0f) || (Previous > 0.0f && Controller <= 0.0f))
		{
			Controller = 0.0f;           // stop at neutral, like the notch on a real master controller
			bControllerDetent = true;
		}
	}

	if (bEmergency && (PC->WasInputKeyJustPressed(EKeys::W) || PC->WasInputKeyJustPressed(EKeys::Up)))
	{
		AddMessage(Speed < 0.01
			? TEXT("The emergency brake is still on. Press X to release it.")
			: TEXT("The emergency brake is on. Wait until the tram stops, then press X."), true);
	}
	if (PC->WasInputKeyJustPressed(EKeys::X))
	{
		Controller = 0.0f;
		if (bEmergency && Speed < 0.01)
		{
			bEmergency = false;
			AddMessage(TEXT("Emergency brake released."));
		}
	}
	if (PC->WasInputKeyJustPressed(EKeys::SpaceBar) && !bEmergency)
	{
		bEmergency = true;
		if (Speed > 0.5)
		{
			Penalise(5, TEXT("Emergency brake! Passengers may be hurt"));
		}
		AddMessage(TEXT("Emergency brake applied. Stop, then press X to release."), true);
	}
	if (PC->WasInputKeyJustPressed(EKeys::O))
	{
		ToggleDoors();
	}
	if (PC->WasInputKeyJustPressed(EKeys::C))
	{
		SetCameraMode((CameraMode + 1) % 3);
	}
	if (PC->WasInputKeyJustPressed(EKeys::B))
	{
		PlayOnce(BellSound);
	}
	if (PC->WasInputKeyJustPressed(EKeys::T) && Weather.IsValid())
	{
		AddMessage(FString::Printf(TEXT("Time of day: %s"), *Weather->CycleTimeOfDay()));
	}
	// Vigilance device (Sicherheitsfahrschaltung): while the tram moves the driver has to show signs of life:
	// work the controller or press V. After 40 s without a sign it chimes; 6 s later it brakes the tram.
	if (bUp || bDown || PC->WasInputKeyJustPressed(EKeys::V) || PC->WasInputKeyJustPressed(EKeys::X) || Speed < 0.3)
	{
		if (VigilanceTime > 40.0 && Speed >= 0.3)
		{
			AddMessage(TEXT("Vigilance acknowledged."));
		}
		VigilanceTime = 0.0;
	}
	else
	{
		const double Before = VigilanceTime;
		VigilanceTime += DeltaSeconds;
		if (Before <= 40.0 && VigilanceTime > 40.0)
		{
			PlayOnce(ChimeSound, 1.0f);
			AddMessage(TEXT("Vigilance: press V or move the controller, or the tram brakes."), true);
		}
		if (Before <= 46.0 && VigilanceTime > 46.0 && !bEmergency)
		{
			bEmergency = true;
			Penalise(3, TEXT("The vigilance device stopped the tram"));
			AddMessage(TEXT("The vigilance device applied the emergency brake. Stop, then press X."), true);
		}
	}
	if (PC->WasInputKeyJustPressed(EKeys::R))
	{
		if (bAtLineEnd && Speed < 0.01 && !bDoorsOpen)
		{
			const int32 Other = (TrackIndex + 1) % Route->GetNumTracks();
			PlaceOnTrack(Other, Route->GetStopDistance(Other, 0) - StartBeforeFirstStop);
			for (UTextRenderComponent* Sign : DestinationSigns)
			{
				// the destination changes over; the line number stays
				const FString Text = Sign->Text.ToString();
				if (Text != TEXT("17"))
				{
					Sign->SetText(FText::FromString(Text.StartsWith(TEXT("17  ")) ? TEXT("17  ") + DestinationOfTrack(Other) : DestinationOfTrack(Other)));
				}
			}
			AddMessage(FString::Printf(TEXT("Changed direction. Line %s to %s. Next stop: %s."), *GetLineName(), *GetDestinationName(), *GetNextStopName()));
		}
		else
		{
			AddMessage(TEXT("You can only change direction when stopped at the end of the track."), true);
		}
	}
}

void ATramPawn::ToggleDoors()
{
	if (Speed > 0.05)
	{
		AddMessage(TEXT("Stop the tram before opening the doors."), true);
		return;
	}
	// the door release only comes once the tram has stood still for a moment (the standstill detection)
	if (!bDoorsOpen && GetGameTime() - StandSince < 0.6)
	{
		return;
	}
	PlayOnce(ChimeSound, 0.7f);
	PlayOnce(DoorSound, 0.8f);
	if (!bDoorsOpen)
	{
		bDoorsOpen = true;
		if (HasNextStop() && FMath::Abs(GetDistanceToNextStop()) <= StopTolerance)
		{
			const double Offset = GetDistanceToNextStop();
			bStopServed = true;
			AddMessage(FString::Printf(TEXT("%s: doors open, %.1f m %s the mark."), *GetNextStopName(), FMath::Abs(Offset), Offset >= 0.0 ? TEXT("before") : TEXT("past")));
			if (FMath::Abs(Offset) > 1.5)
			{
				Penalise(1, FString());
			}
		}
		else
		{
			Penalise(10, TEXT("Doors opened away from a stop"));
		}
		return;
	}

	// closing the doors on people still hurrying to them: they are caught or left behind
	if (!Traffic.IsValid())
	{
		for (TActorIterator<ATrampilotTraffic> It(GetWorld()); It; ++It)
		{
			Traffic = *It;
			break;
		}
	}
	if (Traffic.IsValid())
	{
		const int32 Boarding = Traffic->GetPeopleBoarding();
		if (Boarding > 0)
		{
			Penalise(Boarding > 2 ? 3 : 1, FString::Printf(TEXT("Doors closed on %d passenger%s still boarding"), Boarding, Boarding > 1 ? TEXT("s") : TEXT("")));
		}
	}
	bDoorsOpen = false;
	if (bStopServed)
	{
		bStopServed = false;
		++NextStop;
		if (HasNextStop())
		{
			AddMessage(FString::Printf(TEXT("Doors closed. Next stop: %s."), *GetNextStopName()));
		}
		else
		{
			AddMessage(FString::Printf(TEXT("Last stop served - section complete. Score %d/100. Drive on to the end and press R to turn back."), Score));
		}
	}
	else
	{
		AddMessage(TEXT("Doors closed."));
	}
}

void ATramPawn::UpdateMotion(float DeltaSeconds)
{
	// Forces along the track on a tram of 54.5 t and its passengers, as accelerations (m/s^2).
	constexpr double G = 9.81;
	const double Mass = EmptyMassKg + Passengers * 72.0;
	const USplineComponent* Spline = Route.IsValid() ? Route->GetTrackSpline(TrackIndex) : nullptr;

	// The lie of the track under the tram: rise from front to back, curve under the front bogie.
	if (Spline)
	{
		const double Length = Spline->GetSplineLength();
		const double Back = FMath::Clamp(Distance - GetTramLength(), 0.0, Length);
		const FVector PFront = Spline->GetLocationAtDistanceAlongSpline(FMath::Clamp(Distance, 0.0, Length), ESplineCoordinateSpace::World);
		const FVector PBack = Spline->GetLocationAtDistanceAlongSpline(Back, ESplineCoordinateSpace::World);
		const double Run = FVector::Dist2D(PFront, PBack);
		Grade = Run > 100.0 ? (PFront.Z - PBack.Z) / Run : 0.0;
		const double At = FMath::Clamp(Distance - 300.0, 0.0, Length);
		const FVector D0 = Spline->GetDirectionAtDistanceAlongSpline(FMath::Clamp(At - 400.0, 0.0, Length), ESplineCoordinateSpace::World);
		const FVector D1 = Spline->GetDirectionAtDistanceAlongSpline(FMath::Clamp(At + 400.0, 0.0, Length), ESplineCoordinateSpace::World);
		const double Turn = FMath::Acos(FMath::Clamp(D0.X * D1.X + D0.Y * D1.Y, -1.0, 1.0));
		CurveRadius = Turn > 1.0e-4 ? 8.0 / Turn : 1.0e6;
		CurveSign = (D0.X * D1.Y - D0.Y * D1.X) >= 0.0 ? 1.0 : -1.0;
	}

	// How much the rails will take: dry or wet steel on steel, less at speed.
	const double Wet = Weather.IsValid() ? Weather->GetWetness() : 0.0;
	// Wet leaves in autumn take another third off; sand, which the tram drops in front of the wheels by itself
	// when they start to slip, gives a good part of it back.
	const double Leaves = Weather.IsValid() ? Weather->GetLeafFall() * FMath::Max(Wet, 0.35) : 0.0;
	if (bSanding)
	{
		SandTime -= DeltaSeconds;
		bSanding = SandTime > 0.0 && SandLeft > 0.0;
		SandLeft = FMath::Max(0.0, SandLeft - DeltaSeconds);
	}
	// The first rain after a dry spell turns the dust on the rails into a greasy film, worse than a downpour
	// (which washes it off within minutes): light rain at its start is the slipperiest of all wet rail.
	if (Wet > 0.02)
	{
		RainMinutes += DeltaSeconds / 60.0 * (0.4 + Wet);
	}
	else
	{
		RainMinutes = FMath::Max(0.0, RainMinutes - DeltaSeconds / 60.0 * 0.1);   // dust settles again slowly
	}
	const double Grease = Wet > 0.02 ? FMath::Clamp(1.0 - RainMinutes / 8.0, 0.0, 1.0) * (1.0 - 0.7 * Wet) : 0.0;
	if (Grease > 0.3 && Speed > 1.0 && GetGameTime() - LastGreaseWarning > 120.0)
	{
		LastGreaseWarning = GetGameTime();
		AddMessage(TEXT("First rain on dusty rails: they are greasy. Brake early and gently."), true);
	}
	// compacted snow and slush in the rail grooves: the worst of all
	const double SnowOnRails = Weather.IsValid() ? Weather->GetSnowCover() * 0.6 : 0.0;
	const double Grip = (FMath::Lerp(double(GripDry), double(GripWet), FMath::Max(Wet, SnowOnRails)) * (1.0 - 0.35 * Leaves) * (1.0 - 0.3 * SnowOnRails)
		+ (bSanding ? 0.07 : 0.0))
		* (1.0 - 0.25 * FMath::Min(1.0, Speed / 18.0))
		* (1.0 - 0.2 * Grease);
	CurrentGrip = Grip;

	// Voltage at the pantograph: 600 V, less for every other tram pulling away within a kilometre, and less while
	// this one draws heavy current itself.
	{
		if (!Traffic.IsValid())
		{
			for (TActorIterator<ATrampilotTraffic> It(GetWorld()); It; ++It)
			{
				Traffic = *It;
				break;
			}
		}
		const int32 Others = Traffic.IsValid() ? Traffic->GetTramsPulling(GetActorLocation(), 100000.0) : 0;
		const double Own = FMath::Max(0.0, DriveEffort) / FMath::Max(double(MaxTractionAccel), 0.1);
		const double Target = 600.0 - 38.0 * Others - 25.0 * Own;
		LineVoltage = FMath::FInterpTo(LineVoltage, Target, DeltaSeconds, 2.0);
	}
	// What the driver asks for.
	double Wanted = 0.0;
	if (bEmergency)
	{
		Wanted = -EmergencyBrakeDecel;
	}
	else if (Controller > 0.0f && !bDoorsOpen && DoorOpen <= 0.0f)
	{
		// (traction only with every door shut and locked: the interlock)
		// the motors give a pull up to their power: constant at low speed, falling with 1/v above that
		// The overhead line gives 600 V; every other tram pulling away on the same feeder section pulls the voltage
		// down, and with it the power the motors can draw.
		const double PowerLimit = MotorPowerW * FMath::Square(LineVoltage / 600.0) / (Mass * FMath::Max(Speed, 0.5));
		Wanted = Controller * FMath::Min(double(MaxTractionAccel), PowerLimit);
	}
	else if (Controller < 0.0f)
	{
		Wanted = Controller * ServiceBrakeDecel;
	}
	// Pull and braking build up and fall away at a limited rate; the emergency brake bites at once.
	const double Rate = bEmergency ? 6.0 : MaxJerk;
	DriveEffort = FMath::FInterpConstantTo(DriveEffort, Wanted, DeltaSeconds, Rate);

	// What reaches the rails. The motors drive three of the four bogies; the service brake works on all wheels;
	// the emergency brake adds magnets that grip the rail itself and do not depend on the wheels.
	double Applied = DriveEffort;
	bSliding = false;
	if (DriveEffort > 0.0)
	{
		const double Limit = Grip * G * DrivenShare;
		if (DriveEffort > Limit)
		{
			// The slip control cuts the motors back to what the rails take; only a hard start still spins them.
			const bool bHard = DriveEffort > Limit * 1.35;
			Applied = Limit * (bHard ? 0.8 : 0.96);
			bSliding = bHard && (Speed > 0.2 || Controller > 0.3f);
			StartSanding();
		}
	}
	else if (DriveEffort < 0.0)
	{
		// The electric brake fades out below about 5 km/h and the spring-applied friction brakes take the last
		// metre. Their pads grip harder the slower the wheels turn, so a stop made on full brake ends with a jolt:
		// drivers ease off just before standstill.
		if (!bEmergency && Speed < 1.4)
		{
			Applied *= 1.0 + 0.3 * (1.0 - Speed / 1.4);
		}
		const double Limit = Grip * G + (bEmergency ? 1.1 : 0.0);
		if (-DriveEffort > Limit)
		{
			// Wheel slide protection: when the wheels start to lock it lets the brake off and puts it on again
			// a few times a second, holding the deceleration close to what the rails give, the cab pulsing.
			const bool bHard = -DriveEffort > Limit * 1.35;
			WspPhase += DeltaSeconds * 3.5;
			const double Pulse = 0.5 + 0.5 * FMath::Sin(WspPhase * 2.0 * PI);
			Applied = -Limit * (bHard ? FMath::Lerp(0.72, 0.95, Pulse) : FMath::Lerp(0.88, 0.98, Pulse));
			bSliding = bHard && Speed > 0.5;
			WspActive = Speed > 0.5 ? 0.3 : 0.0;
			StartSanding();
		}
	}
	if (bSliding && GetGameTime() - LastSlideWarning > 6.0)
	{
		LastSlideWarning = GetGameTime();
		AddMessage(DriveEffort > 0.0 ? TEXT("The wheels are spinning on the wet rails. Ease off the power.") : TEXT("The wheels are sliding. Brake earlier on wet rails."), true);
	}

	// Slope, rolling and curve resistance, air.
	const double Slope = -G * Grade;
	const double Rolling = Speed > 0.01 ? G * (0.004 + 0.6 / FMath::Max(CurveRadius, 18.0)) : 0.0;
	const double Air = 0.5 * 1.2 * 0.9 * (2.4 * 3.4) * Speed * Speed / Mass;
	Acceleration = Applied + Slope - Rolling - Air;
	if (GetSpeedKmh() >= MaxSpeedKmh && Acceleration > 0.0)
	{
		Acceleration = 0.0;
	}
	if (bDoorsOpen)
	{
		Speed = 0.0;
		Acceleration = 0.0;
	}
	else if (Speed <= 0.0 && Applied + Slope <= G * 0.004)
	{
		// at a stand the holding brake keeps the tram where it is, on a slope too
		Speed = 0.0;
		Acceleration = 0.0;
	}
	else
	{
		const double Before = Speed;
		Speed = FMath::Max(0.0, Speed + Acceleration * DeltaSeconds);
		if (Before > 0.0 && Speed <= 0.0)
		{
			// the moment of standstill: braked hard to the end, the car snaps back on its springs
			const int32 StandingNow = FMath::Max(0, Passengers - Seats.Num());
			if (!bEmergency && Applied < -1.15 && StandingNow > 0 && GetGameTime() - LastJoltWarning > 6.0)
			{
				LastJoltWarning = GetGameTime();
				Penalise(1, TEXT("Stopping jolt: ease the brake just before the tram stands"));
			}
			CabPitch -= FMath::Clamp(-Applied * 0.5, 0.0, 1.0);
		}
	}
	if (Speed > 0.0)
	{
		StandSince = GetGameTime();
	}

	// Energy at the pantograph: the motors take what they put on the rails plus their losses (about 88 % from
	// wire to wheel), and the auxiliaries (heating, air, lights) about 25 kW, more in winter; the electric brake
	// feeds about 70 % of the braking power back into the wire, while there is a tram on the feeder to take it,
	// and only above the speed where it fades out.
	{
		const double Tractive = Mass * Applied * Speed;                 // W
		const int32 DayNow = Weather.IsValid() ? Weather->GetDayOfYear() : 180;
		const double Auxiliary = (DayNow < 80 || DayNow > 300) ? 45000.0 : 25000.0;
		if (Tractive > 0.0)
		{
			EnergyUsedJ += (Tractive / 0.88 + Auxiliary) * DeltaSeconds;
		}
		else
		{
			EnergyUsedJ += Auxiliary * DeltaSeconds;
			if (!bEmergency && Speed > 1.4)
			{
				const double Receptive = Traffic.IsValid() && Traffic->GetTramsPulling(GetActorLocation(), 100000.0) > 0 ? 1.0 : 0.6;
				EnergyFedBackJ += -Tractive * 0.70 * Receptive * DeltaSeconds;
			}
		}
	}
	// Standing passengers lose their balance when the tram pulls away or brakes harder than about 1.3 m/s^2
	// (seated ones hold on); the more stand, the more it costs.
	const int32 Standing = FMath::Max(0, Passengers - Seats.Num());
	if (Standing > 0 && FMath::Abs(Acceleration) > 1.3 && !bEmergency && GetGameTime() - LastJoltWarning > 6.0)
	{
		LastJoltWarning = GetGameTime();
		Penalise(Standing > 20 ? 3 : 1, FString::Printf(TEXT("%d standing passengers stumbled: %s too hard"), Standing,
			Acceleration < 0.0 ? TEXT("braked") : TEXT("pulled away")));
	}

	// Through a curve the passengers are thrown sideways: more than 1.3 m/s^2 is too much.
	const double Sideways = Speed * Speed / FMath::Max(CurveRadius, 10.0);
	if (Sideways > 1.3 && GetGameTime() - LastCurveWarning > 5.0)
	{
		LastCurveWarning = GetGameTime();
		Penalise(2, FString::Printf(TEXT("Too fast through the curve (radius %.0f m)"), CurveRadius));
	}

	Distance += Speed * 100.0 * DeltaSeconds;
	const double EndDistance = TrackLength() - 100.0;
	if (Distance >= EndDistance)
	{
		Distance = EndDistance;
		if (Speed > 1.0)
		{
			Penalise(20, TEXT("Hit the buffer at the end of the track"));
		}
		Speed = 0.0;
		if (!bAtLineEnd)
		{
			bAtLineEnd = true;
			AddMessage(TEXT("End of the track. Press R to change direction."));
		}
	}

	const double LimitHere = GetSpeedLimitKmh();
	if (GetSpeedKmh() > LimitHere + 2.0)
	{
		SpeedingTime += DeltaSeconds;
		if (GetGameTime() - LastSpeedWarning > 4.0)
		{
			LastSpeedWarning = GetGameTime();
			AddMessage(FString::Printf(TEXT("Too fast! The limit here is %.0f km/h."), LimitHere), true);
		}
		if (SpeedingTime >= 2.0)
		{
			SpeedingTime -= 2.0;
			Penalise(1, FString());
		}
	}
}

void ATramPawn::UpdateStops()
{
	if (HasNextStop() && !bStopServed && GetDistanceToNextStop() < -2.0 * StopTolerance)
	{
		Penalise(15, FString::Printf(TEXT("Missed stop %s"), *GetNextStopName()));
		++NextStop;
	}
}

void ATramPawn::LoadSeats()
{
	Seats.Reset();
	FString Text;
	TSharedPtr<FJsonObject> Root;
	const FString Path = FPaths::ConvertRelativePathToFull(FPaths::ProjectContentDir() / TEXT("Data/Tram.json"));
	if (!bUseModel || !FFileHelper::LoadFileToString(Text, *Path) || !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Root) || !Root.IsValid())
	{
		return;
	}
	Root->TryGetNumberField(TEXT("seat_above_floor"), SeatAboveFloor);
	const TSharedPtr<FJsonObject>* Modules = nullptr;
	if (!Root->TryGetObjectField(TEXT("modules"), Modules) || !Modules)
	{
		return;
	}
	const TArray<FTrainModule>& Train = GetTrain();
	const TSharedPtr<FJsonObject>* DoorLists = nullptr;
	Root->TryGetObjectField(TEXT("doors"), DoorLists);
	Doors.Reset();
	for (int32 Module = 0; Module < NumModules && Module < Train.Num(); ++Module)
	{
		const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
		if (DoorLists && (*DoorLists)->TryGetArrayField(Train[Module].Mesh, Items) && Items)
		{
			for (const TSharedPtr<FJsonValue>& Item : *Items)
			{
				const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
				if (Item->TryGetArray(Row) && Row && Row->Num() >= 3)
				{
					Doors.Add({ Module, FVector((*Row)[0]->AsNumber(), (*Row)[1]->AsNumber(), (*Row)[2]->AsNumber()) });
				}
			}
		}
		Items = nullptr;
		if (!(*Modules)->TryGetArrayField(Train[Module].Mesh, Items) || !Items)
		{
			continue;
		}
		for (const TSharedPtr<FJsonValue>& Item : *Items)
		{
			const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
			if (Item->TryGetArray(Row) && Row && Row->Num() >= 4)
			{
				Seats.Add({ Module, FVector((*Row)[0]->AsNumber(), (*Row)[1]->AsNumber(), (*Row)[2]->AsNumber()), (*Row)[3]->AsNumber() > 0.5 });
			}
		}
	}
}

void ATramPawn::MakeDoorLeaves(AActor* Owner, const TArray<UStaticMeshComponent*>& Modules,
	TArray<UStaticMeshComponent*>& OutLeaves, TArray<FVector>& OutHome, TArray<float>& OutSlide)
{
	UStaticMesh* Leaf = LoadObject<UStaticMesh>(nullptr, TEXT("/Game/Tram/SM_Tram_Door.SM_Tram_Door"), nullptr, LOAD_NoWarn | LOAD_Quiet);
	FString Text;
	TSharedPtr<FJsonObject> Root;
	const FString Path = FPaths::ConvertRelativePathToFull(FPaths::ProjectContentDir() / TEXT("Data/Tram.json"));
	const TSharedPtr<FJsonObject>* Doors = nullptr;
	if (!Leaf || !Owner || !FFileHelper::LoadFileToString(Text, *Path) || !FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Root)
		|| !Root.IsValid() || !Root->TryGetObjectField(TEXT("doors"), Doors) || !Doors)
	{
		return;
	}
	UStaticMesh* SingleLeaf = LoadObject<UStaticMesh>(nullptr, TEXT("/Game/Tram/SM_Tram_DoorSingle.SM_Tram_DoorSingle"), nullptr, LOAD_NoWarn | LOAD_Quiet);
	const TArray<FTrainModule>& Train = GetTrain();
	for (int32 Module = 0; Module < Train.Num() && Module < Modules.Num(); ++Module)
	{
		const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
		if (!Modules[Module] || !(*Doors)->TryGetArrayField(Train[Module].Mesh, Items) || !Items)
		{
			continue;
		}
		for (const TSharedPtr<FJsonValue>& Item : *Items)
		{
			const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
			if (!Item->TryGetArray(Row) || !Row || Row->Num() < 3)
			{
				continue;
			}
			const FVector Middle((*Row)[0]->AsNumber(), (*Row)[1]->AsNumber(), (*Row)[2]->AsNumber());
			if (Row->Num() >= 4 && (*Row)[3]->AsNumber() > 0.5 && SingleLeaf)
			{
				// the narrow front door: one leaf, shut against the front edge of the opening, slides back
				UStaticMeshComponent* Part = NewObject<UStaticMeshComponent>(Owner, MakeUniqueObjectName(Owner, UStaticMeshComponent::StaticClass(), TEXT("DoorLeaf")), RF_Transient);
				Part->SetMobility(EComponentMobility::Movable);
				Part->SetStaticMesh(SingleLeaf);
				Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
				Part->AttachToComponent(Modules[Module], FAttachmentTransformRules::KeepRelativeTransform);
				const FVector Home = Middle + FVector(48.0, -0.5, 0.0);
				Part->SetRelativeLocation(Home);
				Part->SetRelativeScale3D(FVector(-1.0, 1.0, 1.0));
				Part->RegisterComponent();
				OutLeaves.Add(Part);
				OutHome.Add(Home);
				OutSlide.Add(-1.4f);
				continue;
			}
			for (const float Way : { 1.0f, -1.0f })
			{
				UStaticMeshComponent* Part = NewObject<UStaticMeshComponent>(Owner, MakeUniqueObjectName(Owner, UStaticMeshComponent::StaticClass(), TEXT("DoorLeaf")), RF_Transient);
				Part->SetMobility(EComponentMobility::Movable);
				Part->SetStaticMesh(Leaf);
				Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
				Part->AttachToComponent(Modules[Module], FAttachmentTransformRules::KeepRelativeTransform);
				// the leaf's closing edge lies 2.5 cm from the middle of the door; the second leaf is the mirror image
				const FVector Home = Middle + FVector(Way * 2.5, -0.5, 0.0);
				Part->SetRelativeLocation(Home);
				Part->SetRelativeScale3D(FVector(Way, 1.0, 1.0));
				Part->RegisterComponent();
				OutLeaves.Add(Part);
				OutHome.Add(Home);
				OutSlide.Add(Way);
			}
		}
	}
}

void ATramPawn::SetDoorLeaves(const TArray<UStaticMeshComponent*>& Leaves, const TArray<FVector>& Home, const TArray<float>& Slide, float Open)
{
	const float Out = FMath::SmoothStep(0.0f, 0.2f, Open) * 7.0f;
	const float Along = FMath::SmoothStep(0.15f, 1.0f, Open) * 66.0f;
	for (int32 Index = 0; Index < Leaves.Num() && Index < Home.Num() && Index < Slide.Num(); ++Index)
	{
		if (Leaves[Index])
		{
			Leaves[Index]->SetRelativeLocation(Home[Index] + FVector(Slide[Index] * Along, Out, 0.0));
		}
	}
}

void ATramPawn::GetSeats(TArray<FTransform>& Out) const
{
	Out.Reset(Seats.Num());
	for (const FSeat& Seat : Seats)
	{
		const FTransform Module = ModuleMeshes.IsValidIndex(Seat.Module) && ModuleMeshes[Seat.Module] ? ModuleMeshes[Seat.Module]->GetComponentTransform() : GetActorTransform();
		Out.Add(FTransform(FRotator(0.0, Seat.bBackward ? 180.0 : 0.0, 0.0), Seat.Local) * Module);
	}
}

void ATramPawn::MakeDestinationSigns(AActor* Owner, const TArray<UStaticMeshComponent*>& Modules, const FString& Line,
	const FString& Destination, TArray<UTextRenderComponent*>& OutSigns)
{
	// Where the black display fields are on the modules (Tools/build-tram.py: add_nose and add_side_graphics;
	// the cab module is shifted 0.985 m back, the tail is the cab turned round, Blender's Y is Unreal's -Y).
	UMaterialInterface* Unlit = LoadObject<UMaterialInterface>(nullptr, TEXT("/Engine/EngineMaterials/UnlitText.UnlitText"));
	const TArray<FTrainModule>& Train = GetTrain();
	auto Sign = [&](UStaticMeshComponent* Module, const FVector& Where, double Yaw, const FString& Text, float Size)
	{
		UTextRenderComponent* Display = NewObject<UTextRenderComponent>(Owner, MakeUniqueObjectName(Owner, UTextRenderComponent::StaticClass(), TEXT("Destination")), RF_Transient);
		Display->SetMobility(EComponentMobility::Movable);
		Display->AttachToComponent(Module, FAttachmentTransformRules::KeepRelativeTransform);
		Display->SetRelativeLocationAndRotation(Where, FRotator(0.0, Yaw, 0.0));
		Display->SetHorizontalAlignment(EHTA_Center);
		Display->SetVerticalAlignment(EVRTA_TextCenter);
		Display->SetWorldSize(Size);
		Display->SetTextRenderColor(FColor(255, 214, 130));     // the warm white of the LED displays
		Display->SetCastShadow(false);
		if (Unlit)
		{
			Display->SetTextMaterial(Unlit);
		}
		Display->SetText(FText::FromString(Text));
		Display->RegisterComponent();
		OutSigns.Add(Display);
	};
	for (int32 Index = 0; Index < Modules.Num() && Index < Train.Num(); ++Index)
	{
		UStaticMeshComponent* Module = Modules[Index];
		if (!Module)
		{
			continue;
		}
		const FString& Mesh = Train[Index].Mesh;
		if (Mesh == TEXT("SM_Tram_Cab") || Mesh == TEXT("SM_Tram_Tail"))
		{
			const double Out = Mesh == TEXT("SM_Tram_Cab") ? 1.0 : -1.0;
			Sign(Module, FVector(Out * 301.0, 0.0, 317.0), Out > 0.0 ? 0.0 : 180.0, Line, 30.0f);
			Sign(Module, FVector(Out * 301.0, 0.0, 286.0), Out > 0.0 ? 0.0 : 180.0, Destination, 13.0f);
		}
		else if (Mesh == TEXT("SM_Tram_Long"))
		{
			Sign(Module, FVector(0.0, 121.3, 258.0), 90.0, Line + TEXT("  ") + Destination, 17.0f);
		}
	}
}

void ATramPawn::GetStandingSpots(TArray<FTransform>& Out) const
{
	// In the open area inside every door: four places, two by the door and two further in, on the floor
	// (37 cm above the rail; the door point lies on the outside of the body, +Y)
	Out.Reset();
	if (!bUseModel)
	{
		return;
	}
	static const FVector2D Offsets[] = { FVector2D(-38.0, -75.0), FVector2D(38.0, -75.0), FVector2D(-30.0, -130.0), FVector2D(32.0, -125.0) };
	for (const FDoor& Door : Doors)
	{
		if (!ModuleMeshes.IsValidIndex(Door.Module) || !ModuleMeshes[Door.Module])
		{
			continue;
		}
		const FTransform Module = ModuleMeshes[Door.Module]->GetComponentTransform();
		for (int32 Index = 0; Index < 4; ++Index)
		{
			const FVector Local(Door.Local.X + Offsets[Index].X, Door.Local.Y + Offsets[Index].Y, 37.0);
			// people face along the car, some forwards, some back
			Out.Add(FTransform(FRotator(0.0, Index % 2 == 0 ? 0.0 : 180.0, 0.0), Local) * Module);
		}
	}
}

void ATramPawn::GetDoorPoints(TArray<FVector>& Out) const
{
	Out.Reset();
	if (!bUseModel)
	{
		return;
	}
	for (const FDoor& Door : Doors)
	{
		if (ModuleMeshes.IsValidIndex(Door.Module) && ModuleMeshes[Door.Module])
		{
			// on the platform, a step outside the door
			Out.Add(ModuleMeshes[Door.Module]->GetComponentTransform().TransformPosition(Door.Local + FVector(0.0, 30.0, 0.0)));
		}
	}
}

const TArray<ATramPawn::FTrainModule>& ATramPawn::GetTrain()
{
	static TArray<FTrainModule> Train;
	if (Train.Num() == 0)
	{
		FString Text;
		TSharedPtr<FJsonObject> Root;
		const FString Path = FPaths::ConvertRelativePathToFull(FPaths::ProjectContentDir() / TEXT("Data/Tram.json"));
		const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
		if (FFileHelper::LoadFileToString(Text, *Path) && FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Root) && Root.IsValid()
			&& Root->TryGetArrayField(TEXT("train"), Items) && Items)
		{
			for (const TSharedPtr<FJsonValue>& Item : *Items)
			{
				const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
				if (Item->TryGetArray(Row) && Row && Row->Num() >= 2 && Train.Num() < NumModules)
				{
					Train.Add({ (*Row)[0]->AsString(), (*Row)[1]->AsNumber() });
				}
			}
		}
		if (Train.Num() == 0)
		{
			Train.Add({ TEXT("SM_Tram_Cab"), 643.0 });      // so that there is always something to drive
		}
	}
	return Train;
}

double ATramPawn::GetTramLength()
{
	double Length = 0.0;
	for (const FTrainModule& Module : GetTrain())
	{
		Length += Module.Length + ModuleGap;
	}
	return Length;
}

void ATramPawn::UpdateBody()
{
	const USplineComponent* Spline = Route.IsValid() ? Route->GetTrackSpline(TrackIndex) : nullptr;
	if (!Spline)
	{
		return;
	}
	const double Length = Spline->GetSplineLength();
	auto PointAt = [Spline, Length](double D)
	{
		return Spline->GetLocationAtDistanceAlongSpline(FMath::Clamp(D, 0.0, Length), ESplineCoordinateSpace::World);
	};

	const TArray<FTrainModule>& Train = GetTrain();
	double Front = Distance;
	for (int32 Module = 0; Module < NumModules; ++Module)
	{
		const double ThisLength = (bUseModel && Train.IsValidIndex(Module)) ? Train[Module].Length : ModuleLength;
		const FVector PFront = PointAt(Front);
		const FVector PBack = PointAt(Front - ThisLength);
		Front -= ThisLength + ModuleGap;
		const FVector Mid = (PFront + PBack) * 0.5;
		const FRotator Rot = (PFront - PBack).GetSafeNormal().Rotation();
		if (bUseModel)
		{
			// seen from outside each body leans out of a curve on its springs, a little behind the one in front
			FRotator Leaning = Rot;
			Leaning.Roll = FMath::Clamp(Speed * Speed / FMath::Max(CurveRadius, 10.0) * CurveSign * 0.9, -1.8, 1.8)
				+ FMath::Min(Speed / 16.0, 1.0) * 0.08 * FMath::Sin(GetGameTime() * 6.1 + Module * 1.7);
			ModuleMeshes[Module]->SetWorldLocationAndRotation(Mid, Leaning);
			if (Module == 0)
			{
				SetActorLocationAndRotation(PFront, Rot);
			}
			continue;
		}
		for (int32 Part = 0; Part < NumParts; ++Part)
		{
			const FPartShape& Shape = PartShapes[Part];
			ModuleParts[Module * NumParts + Part]->SetWorldLocationAndRotation(Mid + FVector(0.0, 0.0, 0.5 * (Shape.ZMin + Shape.ZMax)), Rot);
		}
		if (Module == 0)
		{
			SetActorLocationAndRotation(PFront, Rot);
		}
	}
}
